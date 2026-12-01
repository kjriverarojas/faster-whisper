#!/usr/bin/env python3
"""media-intelligence: one workflow for authorized URLs, videos, audio and images.

  media_intel.py run INPUT... -o OUT       full pipeline (download → audio →
                                          transcript → frames → OCR → sync →
                                          reports)
  media_intel.py download URL...          download only (yt-dlp / gallery-dl)
  media_intel.py transcribe FILE...       transcript TXT/JSON/SRT/VTT
  media_intel.py frames VIDEO             scenes, representative frames,
                                          contact sheets (or --every N s)
  media_intel.py ocr IMAGE|VIDEO...       OCR → TXT/Markdown/JSON
  media_intel.py attach-analysis OUT      merge Claude's analysis.md
  media_intel.py doctor                   check tools, versions, hardware

Only process content you own or are permitted to download and analyse.
"""

import argparse
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from mi import acquire, hardware  # noqa: E402


def log(msg):
    print(msg, file=sys.stderr, flush=True)


def slug(s, n=60):
    s = re.sub(r"[^\w\-]+", "_", str(s), flags=re.UNICODE).strip("_")
    return (s[:n] or "item").rstrip("_")


# ------------------------------------------------------------------ run ---
def process_item(it, out_root, args, hw, used):
    from mi import report

    src = it["source"]
    title = (src.get("title") or src.get("description", "")[:80].strip()
             if src.get("downloader") != "gallery-dl" else
             src.get("title") or src.get("filename")) or Path(it["path"]).stem
    name = slug(src.get("filename") if src.get("downloader") == "gallery-dl"
                and src.get("filename") else Path(it["path"]).stem)
    while name in used:
        name += "_"
    used.add(name)
    out = Path(out_root) / name
    out.mkdir(parents=True, exist_ok=True)
    item = {"title": title, "kind": it["kind"], "path": str(it["path"]),
            "out_dir": str(out), "source": it["source"], "probe": it["probe"],
            "hardware": {k: hw[k] for k in ("cpu_threads", "device", "compute_type")},
            "timings": {}}
    log(f"\n=== {title} [{it['kind']}] → {out}")
    has_audio = bool(it["probe"].get("audio"))

    if it["kind"] in ("video", "audio") and has_audio and not args.no_transcribe:
        from mi import transcribe as T
        t0 = time.time()
        wav = T.extract_audio(it["path"], out / "audio_16k.wav")
        model = T.load_model(hw, args.model)
        item["transcript"] = T.transcribe(model, wav, args.language, args.prefer,
                                          args.beam_size)
        if not args.keep_audio:
            wav.unlink(missing_ok=True)
        item["timings"]["transcription"] = round(time.time() - t0, 2)
        tr = item["transcript"]
        if tr:
            log(f"[whisper] {tr['language']} ({tr['language_probability']:.2f}), "
                f"{len(tr['segments'])} segments, RTF {tr['real_time_factor']}")

    if it["kind"] == "video" and not args.no_frames:
        from mi import vision
        t0 = time.time()
        item["vision"] = vision.analyze_video(
            it["path"], out, sample_fps=args.sample_fps,
            threshold=args.scene_threshold, min_scene=args.min_scene,
            max_gap=args.max_gap, max_frames=args.max_frames, title=title,
            drift=args.drift)
        item["timings"]["frames"] = round(time.time() - t0, 2)

    if not args.no_ocr:
        from mi import ocr
        t0 = time.time()
        if item.get("vision"):
            v = item["vision"]
            item["ocr_spans"] = ocr.ocr_frames(v["frames"], args.ocr_langs,
                                               args.ocr_min_conf)
            for sp in item["ocr_spans"]:   # text stays up until its scene ends
                last = v["frames"][sp["frames"][-1]]
                sp["end"] = max(sp["end"], v["scenes"][last["scene"]]["end"])
        if it["kind"] == "image":
            item["images"] = [{"index": 0, "path": str(it["path"]),
                               "ocr": ocr.ocr_image(it["path"], args.ocr_langs,
                                                    args.ocr_min_conf)}]
        item["timings"]["ocr"] = round(time.time() - t0, 2)
    elif it["kind"] == "image":
        item["images"] = [{"index": 0, "path": str(it["path"])}]

    files = report.write_outputs(item, out)
    log(f"[done] {len(files)} files in {out}")
    return item


def cmd_run(args):
    hw = hardware.detect()
    log("[hw] " + hardware.describe(hw))
    items = acquire.collect(args.inputs, args.library, args.cookies,
                            args.downloader, args.playlist)
    if not items:
        log("nothing to process")
        return 1
    out_root = Path(args.out)
    out_root.mkdir(parents=True, exist_ok=True)
    results, used, rc = [], set(), 0
    for it in items:
        try:
            results.append(process_item(it, out_root, args, hw, used))
        except Exception as e:  # noqa: BLE001 - keep going
            rc = 1
            log(f"[error] {it['path']}: {e}")
    index = [{"title": r["title"], "kind": r["kind"], "out_dir": r["out_dir"],
              "report": str(Path(r["out_dir"]) / "report.md"),
              "brief": str(Path(r["out_dir"]) / "claude_brief.md"),
              "language": (r.get("transcript") or {}).get("language"),
              "scenes": len((r.get("vision") or {}).get("scenes", [])),
              "timings": r["timings"]} for r in results]
    (out_root / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=2),
                                         encoding="utf-8")
    md = ["# media-intelligence run", ""] + [
        f"- [{r['title']}]({Path(r['report']).relative_to(out_root)}) — {r['kind']}"
        f", lang {r['language']}, scenes {r['scenes']}" for r in index]
    (out_root / "index.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print(json.dumps(index, ensure_ascii=False, indent=2))
    return rc


# ------------------------------------------------------- sub-commands ---
def cmd_download(args):
    for url in args.urls:
        for p, meta in acquire.download(url, args.library, args.cookies,
                                        args.downloader, args.playlist):
            print(p)
    return 0


def cmd_transcribe(args):
    from mi import transcribe as T
    hw = hardware.detect()
    log("[hw] " + hardware.describe(hw))
    model = T.load_model(hw, args.model)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    for f in args.files:
        wav = T.extract_audio(f, out / (slug(Path(f).stem) + ".16k.wav"))
        res = T.transcribe(model, wav, args.language, args.prefer, args.beam_size)
        wav.unlink(missing_ok=True)
        for p in T.write_transcript_files(res, out / slug(Path(f).stem)):
            print(p)
    return 0


def cmd_frames(args):
    from mi import vision
    out = Path(args.out)
    if args.every or args.fps:
        frames = vision.extract_frames(args.video, out / "frames", args.every, args.fps)
        sheets = vision.contact_sheets(frames, out / "contact_sheet",
                                       title=Path(args.video).name)
        res = {"frames": frames, "contact_sheets": sheets}
    else:
        res = vision.analyze_video(args.video, out, args.sample_fps,
                                   args.scene_threshold, args.min_scene,
                                   args.max_gap, args.max_frames,
                                   title=Path(args.video).name, drift=args.drift)
    (out / "frames.json").write_text(json.dumps(res, indent=2), encoding="utf-8")
    print(out / "frames.json")
    return 0


def cmd_ocr(args):
    from mi import ocr, vision
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    spans = []
    for f in args.files:
        kind, _ = acquire.probe(f)
        if kind == "video":
            res = vision.analyze_video(f, out / slug(Path(f).stem),
                                       max_frames=args.max_frames)
            for sp in ocr.ocr_frames(res["frames"], args.ocr_langs, args.ocr_min_conf):
                spans.append(dict(sp, source=Path(f).name))
        else:
            r = ocr.ocr_image(f, args.ocr_langs, args.ocr_min_conf)
            spans.append({"start": None, "end": None, "text": r["text"],
                          "frames": [0], "mean_conf": r["mean_conf"],
                          "source": Path(f).name, "lines": r["lines"]})
    for p in ocr.write_ocr_files(spans, out / "ocr", title="OCR results"):
        print(p)
    return 0


def cmd_attach(args):
    from mi import report
    for p in report.attach_analysis(args.out_dir, args.file):
        print(p)
    return 0


def _ver(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True,
                              timeout=20).stdout.splitlines()[0].strip()
    except Exception:
        return None


def cmd_doctor(args):
    hw = hardware.detect()
    rep = {"hardware": hw, "tools": {}, "python": {}}
    for name, cmd in {"ffmpeg": ["ffmpeg", "-version"],
                      "ffprobe": ["ffprobe", "-version"],
                      "yt-dlp": ["yt-dlp", "--version"],
                      "gallery-dl": ["gallery-dl", "--version"],
                      "tesseract": ["tesseract", "--version"],
                      "deno": ["deno", "--version"]}.items():
        rep["tools"][name] = _ver(cmd) if shutil.which(cmd[0]) else None
    for mod in ("faster_whisper", "ctranslate2", "av", "cv2", "pytesseract",
                "yt_dlp", "gallery_dl", "numpy"):
        try:
            m = __import__(mod)
            v = getattr(m, "__version__", None) or getattr(
                getattr(m, "version", None), "__version__", None)
            rep["python"][mod] = v or "installed"
        except Exception as e:  # noqa: BLE001
            rep["python"][mod] = f"MISSING ({e.__class__.__name__})"
    from mi import ocr
    rep["tesseract_langs"] = sorted(ocr.available_langs())
    try:
        from huggingface_hub import snapshot_download
        p = snapshot_download(f"Systran/faster-whisper-{args.model}",
                              local_files_only=True)
        rep["whisper_model"] = p
    except Exception:
        rep["whisper_model"] = None
    print(json.dumps(rep, indent=2))
    missing = [k for k, v in rep["python"].items() if str(v).startswith("MISSING")]
    missing += [k for k in ("ffmpeg", "ffprobe", "tesseract") if not rep["tools"][k]]
    missing += [l for l in ("spa", "eng") if l not in rep["tesseract_langs"]]
    if not rep["whisper_model"]:
        missing.append(f"whisper model '{args.model}' (not cached)")
    log("[doctor] " + ("OK" if not missing else "missing: " + ", ".join(missing)))
    log("[doctor] optional: deno " + ("found" if rep["tools"]["deno"] else
                                       "not found (needed by yt-dlp for YouTube)"))
    return 1 if missing else 0


# ----------------------------------------------------------------- main ---
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common_dl(p):
        p.add_argument("--library", default=str(acquire.DEFAULT_LIBRARY),
                       help="download library (organised by source/date)")
        p.add_argument("--cookies", help="cookies.txt for content you may access")
        p.add_argument("--downloader", choices=["yt-dlp", "gallery-dl"],
                       help="force a downloader (default: automatic)")
        p.add_argument("--playlist", action="store_true",
                       help="download whole playlists (default: single item)")

    def common_asr(p):
        p.add_argument("--model", default="small")
        p.add_argument("--language", default="auto")
        p.add_argument("--prefer", default="",
                       help="restrict auto-detection to these, e.g. es,en")
        p.add_argument("--beam-size", type=int, default=5)

    def common_vis(p):
        p.add_argument("--sample-fps", type=float, default=2.0)
        p.add_argument("--scene-threshold", type=float, default=0.35)
        p.add_argument("--min-scene", type=float, default=1.0)
        p.add_argument("--max-gap", type=float, default=30.0,
                       help="extra frame at least every N s inside long scenes")
        p.add_argument("--max-frames", type=int, default=60)
        p.add_argument("--drift", type=float, default=0.03,
                       help="new segment when this share of pixels changed "
                            "and the picture settled (0 = off)")

    def common_ocr(p):
        p.add_argument("--ocr-langs", default="spa+eng")
        p.add_argument("--ocr-min-conf", type=float, default=55)

    p = sub.add_parser("run", help="full pipeline")
    p.add_argument("inputs", nargs="+")
    p.add_argument("-o", "--out", default="media-intel-out")
    p.add_argument("--no-transcribe", action="store_true")
    p.add_argument("--no-frames", action="store_true")
    p.add_argument("--no-ocr", action="store_true")
    p.add_argument("--keep-audio", action="store_true")
    common_dl(p); common_asr(p); common_vis(p); common_ocr(p)
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("download", help="download only")
    p.add_argument("urls", nargs="+")
    common_dl(p)
    p.set_defaults(func=cmd_download)

    p = sub.add_parser("transcribe", help="transcribe audio/video files")
    p.add_argument("files", nargs="+")
    p.add_argument("-o", "--out", default="transcripts")
    common_asr(p)
    p.set_defaults(func=cmd_transcribe)

    p = sub.add_parser("frames", help="scenes, frames, contact sheets")
    p.add_argument("video")
    p.add_argument("-o", "--out", default="frames-out")
    p.add_argument("--every", type=float, help="plain extraction: one frame every N s")
    p.add_argument("--fps", type=float, help="plain extraction at this rate")
    common_vis(p)
    p.set_defaults(func=cmd_frames)

    p = sub.add_parser("ocr", help="OCR images or videos")
    p.add_argument("files", nargs="+")
    p.add_argument("-o", "--out", default="ocr-out")
    p.add_argument("--max-frames", type=int, default=60)
    common_ocr(p)
    p.set_defaults(func=cmd_ocr)

    p = sub.add_parser("attach-analysis", help="merge Claude's analysis.md")
    p.add_argument("out_dir")
    p.add_argument("--file", help="analysis file (default OUT/analysis.md)")
    p.set_defaults(func=cmd_attach)

    p = sub.add_parser("doctor", help="check installation")
    p.add_argument("--model", default="small")
    p.set_defaults(func=cmd_doctor)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
