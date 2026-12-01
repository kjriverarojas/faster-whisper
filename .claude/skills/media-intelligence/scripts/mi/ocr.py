"""OCR with Tesseract (spa+eng) on images, screenshots and video frames.

OpenCV preprocessing: grayscale, upscale small images, light denoise, then
two binarisations (Otsu and adaptive). Tesseract runs on the variants and
the result with the best confidence-weighted word count wins. Words under
`min_conf` are dropped. Text repeated across consecutive video frames is
merged into one time range.
"""

import difflib
import json
import re
from pathlib import Path

import cv2
import numpy as np
import pytesseract

DEFAULT_LANGS = "spa+eng"


def available_langs():
    try:
        return set(pytesseract.get_languages(config=""))
    except Exception:
        return set()


def _variants(img):
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    h, w = g.shape[:2]
    scale = 1.0
    if w < 1400:                       # Tesseract likes ~30 px glyphs
        scale = min(3.0, 1400 / max(w, 1))
        g = cv2.resize(g, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    g = cv2.fastNlMeansDenoising(g, None, 7, 7, 21) if g.size < 6e6 else g
    _, otsu = cv2.threshold(g, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    if np.mean(otsu) < 127:            # light text on dark background
        otsu = 255 - otsu
    adapt = cv2.adaptiveThreshold(g, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                                  cv2.THRESH_BINARY, 31, 10)
    if np.mean(adapt) < 127:
        adapt = 255 - adapt
    return {"gray": g, "otsu": otsu, "adaptive": adapt}, scale


def _run(img, langs, psm, min_conf):
    d = pytesseract.image_to_data(img, lang=langs, config=f"--oem 1 --psm {psm}",
                                  output_type=pytesseract.Output.DICT)
    lines, words = {}, []
    for i, txt in enumerate(d["text"]):
        txt = (txt or "").strip()
        conf = float(d["conf"][i])
        if not txt or conf < min_conf:
            continue
        # drop single-character noise unless it is a digit or letter word
        if len(txt) == 1 and not txt.isalnum():
            continue
        key = (d["block_num"][i], d["par_num"][i], d["line_num"][i])
        words.append({"text": txt, "conf": round(conf, 1),
                      "box": [d["left"][i], d["top"][i], d["width"][i],
                              d["height"][i]]})
        lines.setdefault(key, []).append((d["left"][i], txt, conf, words[-1]["box"]))
    out_lines = []
    for key in sorted(lines):
        ws = sorted(lines[key])
        xs = [b[0] for _, _, _, b in ws]
        ys = [b[1] for _, _, _, b in ws]
        x2 = [b[0] + b[2] for _, _, _, b in ws]
        y2 = [b[1] + b[3] for _, _, _, b in ws]
        out_lines.append({"text": " ".join(t for _, t, _, _ in ws),
                          "conf": round(float(np.mean([c for _, _, c, _ in ws])), 1),
                          "box": [min(xs), min(ys), max(x2) - min(xs),
                                  max(y2) - min(ys)]})
    return out_lines, words


def ocr_image(path_or_img, langs=DEFAULT_LANGS, min_conf=55, psm=3):
    img = cv2.imread(str(path_or_img)) if not isinstance(path_or_img, np.ndarray) \
        else path_or_img
    if img is None:
        raise ValueError(f"cannot read image {path_or_img}")
    variants, scale = _variants(img)
    best = None
    for name, v in variants.items():
        lines, words = _run(v, langs, psm, min_conf)
        score = sum(w["conf"] * len(w["text"]) for w in words)
        if best is None or score > best[0]:
            best = (score, name, lines, words)
    _, name, lines, words = best
    for item in lines + words:         # boxes back to original pixels
        item["box"] = [int(round(v / scale)) for v in item["box"]]
    text = "\n".join(l["text"] for l in lines)
    return {"text": text, "lines": lines, "word_count": len(words),
            "mean_conf": round(float(np.mean([w["conf"] for w in words])), 1)
            if words else None,
            "variant": name, "langs": langs,
            "size": [int(img.shape[1]), int(img.shape[0])]}


def _norm(s):
    return re.sub(r"\W+", " ", s.lower()).strip()


def ocr_cached(path, langs=DEFAULT_LANGS, min_conf=55, cache=None):
    """ocr_image with a persistent cache keyed by image SHA-256 + settings."""
    if cache is None:
        return ocr_image(path, langs, min_conf)
    from .state import params_key, sha256_file
    key = sha256_file(path)[:32] + "-" + params_key(
        {"langs": langs, "min_conf": min_conf, "v": 1,
         "tesseract": str(pytesseract.get_tesseract_version())})
    hit = cache.get("ocr", key)
    if hit is not None:
        return dict(hit, cached=True)
    return cache.put("ocr", key, ocr_image(path, langs, min_conf))


def ocr_frames(frames, langs=DEFAULT_LANGS, min_conf=55, similarity=0.85,
               skip_duplicates=True, cache=None):
    """OCR each frame dict ({index,time,path,...}); add 'ocr' to it and
    return merged text spans [{start,end,text,frames}]."""
    spans = []
    seen = {}
    for fr in frames:
        dup = fr.get("duplicate_of")
        if skip_duplicates and dup is not None and dup in seen:
            fr["ocr"] = dict(seen[dup], copied_from=dup)
        else:
            fr["ocr"] = ocr_cached(fr["path"], langs, min_conf, cache)
            seen[fr["index"]] = fr["ocr"]
        text = fr["ocr"]["text"].strip()
        if not text:
            continue
        t = fr.get("time")
        if spans and difflib.SequenceMatcher(
                None, _norm(spans[-1]["text"]), _norm(text)).ratio() >= similarity:
            sp = spans[-1]
            sp["frames"].append(fr["index"])
            if t is not None:
                sp["end"] = t
            if len(text) > len(sp["text"]):
                sp["text"] = text
            continue
        spans.append({"start": t, "end": t, "text": text,
                      "frames": [fr["index"]],
                      "mean_conf": fr["ocr"]["mean_conf"]})
    return spans


def write_ocr_files(spans, base, title="OCR"):
    """TXT, Markdown and JSON exports of OCR spans."""
    from .transcribe import ts
    base = Path(base)
    txt, md = [], [f"# {title}", ""]
    for sp in spans:
        when = (f"[{ts(sp['start'])} - {ts(sp['end'])}]"
                if sp.get("start") is not None else f"[{sp.get('source', 'image')}]")
        txt += [when, sp["text"], ""]
        md += [f"### {when}  ", f"*frames {', '.join(map(str, sp['frames']))}"
               f" · confidence {sp.get('mean_conf')}*", "", "```text",
               sp["text"], "```", ""]
    base.with_suffix(".txt").write_text("\n".join(txt), encoding="utf-8")
    base.with_suffix(".md").write_text("\n".join(md), encoding="utf-8")
    base.with_suffix(".json").write_text(
        json.dumps(spans, ensure_ascii=False, indent=2), encoding="utf-8")
    return [base.with_suffix(e) for e in (".txt", ".md", ".json")]
