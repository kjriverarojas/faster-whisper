"""Synchronise transcript, frames and OCR on one timeline; write reports.

Per item the output folder holds:
  analysis.json        everything, machine-readable (the file Claude reads)
  report.md / .txt     human-readable report with a timeline
  claude_brief.md      compact brief + instructions for Claude's analysis
  transcript.{txt,json,srt,vtt}, onscreen_text.{txt,md,json,vtt}
  frames/, contact_sheet_NN.jpg
"""

import json
import re
from collections import Counter
from pathlib import Path

from .state import portable, write_json
from .transcribe import ts, write_vtt, write_srt

STOP = set("""
a al algo algunas algunos ante antes como con contra cual cuando de del desde
donde durante e el ella ellas ellos en entre era es esa esas ese eso esos esta
estas este esto estos fue ha hay la las le les lo los mas más me mi mis muy
nada ni no nos o os otra otro para pero poco por porque que qué quien se sea
ser si sí sin sobre su sus también te tiene todo tu tus un una uno unos y ya
yo vamos hoy
the a an and are as at be been but by can could did do does for from had has
have he her his how i if in into is it its just me my no not of on or our out
so than that the their them then there these they this to too up us was we
were what when which who will with would you your
""".split())

ANALYSIS_START = "<!-- claude-analysis:start -->"
ANALYSIS_END = "<!-- claude-analysis:end -->"


def _overlap(a0, a1, b0, b1):
    return max(0.0, min(a1, b1) - max(a0, b0))


def keywords(texts, n=20):
    words = re.findall(r"[^\W\d_]{3,}", " ".join(texts).lower())
    c = Counter(w for w in words if w not in STOP)
    return [w for w, _ in c.most_common(n)]


def build_timeline(transcript, vision, ocr_spans, window=3.0):
    """Attach speech and on-screen text to every scene and frame."""
    segs = (transcript or {}).get("segments", [])
    words = [w for s in segs for w in s.get("words", [])]
    timeline = []
    for sc in (vision or {}).get("scenes", []):
        a, b = sc["start"], sc["end"]
        speech = [s for s in segs if _overlap(a, b, s["start"], s["end"])
                  >= 0.5 * min(s["end"] - s["start"], b - a, 1.0)]
        screen = [o for o in ocr_spans if o.get("start") is not None
                  and _overlap(a, b, o["start"], max(o["end"], o["start"] + 0.2)) > 0.1]
        timeline.append({
            "scene": sc["index"], "start": a, "end": b,
            "timecode": f"{ts(a)} - {ts(b)}",
            "frames": sc.get("frames", []),
            "speech": " ".join(s["text"] for s in speech).strip(),
            "speech_segments": [s["id"] for s in speech],
            "onscreen_text": [o["text"] for o in screen],
        })
    for fr in (vision or {}).get("frames", []):
        t = fr["time"]
        near = [w["word"] for w in words
                if w["end"] >= t - window and w["start"] <= t + window]
        fr["speech_near"] = " ".join(near)
    if not timeline and segs:          # audio only: one row per segment
        timeline = [{"start": s["start"], "end": s["end"],
                     "timecode": f"{ts(s['start'])} - {ts(s['end'])}",
                     "speech": s["text"], "frames": [], "onscreen_text": []}
                    for s in segs]
    return timeline


def _ocr_cues(spans, vision):
    times = sorted(f["time"] for f in (vision or {}).get("frames", []))
    dur = (vision or {}).get("video", {}).get("duration") or 0
    cues = []
    for sp in spans:
        if sp.get("start") is None:
            continue
        later = [t for t in times if t > sp["start"]]
        end = sp["end"] if sp["end"] > sp["start"] else (
            later[0] if later else max(dur, sp["start"] + 2))
        cues.append({"start": sp["start"], "end": end,
                     "text": sp["text"].replace("\n", " / ")})
    return cues


def write_outputs(item, out_dir):
    """item: dict with source, kind, probe, transcript, vision, ocr, images."""
    out = Path(out_dir)
    tr = item.get("transcript")
    vis = item.get("vision")
    spans = item.get("ocr_spans", [])
    images = item.get("images", [])
    item["timeline"] = build_timeline(tr, vis, spans)
    texts = [s["text"] for s in (tr or {}).get("segments", [])] + \
            [s["text"] for s in spans] + [i["ocr"]["text"] for i in images if i.get("ocr")]
    item["keywords"] = keywords(texts)
    files = []

    if tr:
        from .transcribe import write_transcript_files
        files += write_transcript_files(tr, out / "transcript")
    if spans or images:
        from .ocr import write_ocr_files
        all_spans = spans + [{"start": None, "end": None, "text": i["ocr"]["text"],
                              "frames": [i["index"]], "mean_conf": i["ocr"]["mean_conf"],
                              "source": Path(i["path"]).name}
                             for i in images if i.get("ocr", {}).get("text")]
        files += write_ocr_files(all_spans, out / "onscreen_text",
                                 title=f"On-screen text — {item['title']}")
        cues = _ocr_cues(spans, vis)
        if cues:
            write_vtt(cues, out / "onscreen_text.vtt")
            files.append(out / "onscreen_text.vtt")
    if tr or spans:     # one subtitle track with speech + [on-screen] text
        cues = [{"start": s["start"], "end": s["end"], "text": s["text"]}
                for s in (tr or {}).get("segments", [])]
        cues += [dict(c, text=f"[on screen] {c['text']}") for c in _ocr_cues(spans, vis)]
        cues.sort(key=lambda c: (c["start"], c["end"]))
        write_srt(cues, out / "combined.srt")
        write_vtt(cues, out / "combined.vtt")
        files += [out / "combined.srt", out / "combined.vtt"]

    files += [out / "report.md", out / "report.txt", out / "claude_brief.md"]
    item["files"] = [str(f) for f in files] + [str(out / "analysis.json")]
    md, txt = render_report(item)
    (out / "report.md").write_text(portable(md), encoding="utf-8")
    (out / "report.txt").write_text(portable(txt), encoding="utf-8")
    (out / "claude_brief.md").write_text(portable(render_brief(item, out)),
                                         encoding="utf-8")
    write_json(out / "analysis.json", item, make_portable=True)
    return item["files"]


def _rel(p, out):
    try:
        return str(Path(p).relative_to(out))
    except ValueError:
        return str(p)


def render_report(item):
    out = Path(item["out_dir"])
    tr, vis = item.get("transcript"), item.get("vision")
    src = item.get("source", {})
    pr = item.get("probe", {})
    md = [f"# {item['title']}", ""]
    meta = [("Kind", item["kind"]),
            ("Source", src.get("webpage_url") or src.get("source_url") or src.get("local_path")),
            ("Downloaded with", src.get("downloader")),
            ("Uploader", src.get("uploader") or src.get("author") or src.get("artist")),
            ("Published", src.get("upload_date") or src.get("date")),
            ("License", src.get("license")),
            ("Duration", ts(pr["duration"]) if pr.get("duration") else None),
            ("Resolution", f"{pr['video'][0]['width']}x{pr['video'][0]['height']}"
             if pr.get("video") else None),
            ("Spoken language", f"{tr['language']} ({tr['language_probability']:.2f})"
             if tr else None),
            ("Scenes / frames", f"{len(vis['scenes'])} / {len(vis['frames'])}" if vis else None),
            ("Keywords", ", ".join(item.get("keywords", [])[:12]) or None),
            ("Media file", str(item["path"]))]
    md += [f"- **{k}:** {v}" for k, v in meta if v]
    md += ["", "## Analysis", "", ANALYSIS_START,
           "_Not written yet. Claude adds the summary, structured notes and "
           "actionable insights here (see claude_brief.md)._", ANALYSIS_END, ""]
    if vis and vis.get("contact_sheets"):
        md += ["## Contact sheets", ""]
        md += [f"![contact sheet]({_rel(s, out)})" for s in vis["contact_sheets"]]
        md.append("")
    if item.get("timeline"):
        md += ["## Timeline", "", "| Time | Frame | Speech | On screen |",
               "| --- | --- | --- | --- |"]
        frames = {f["index"]: f for f in (vis or {}).get("frames", [])}
        for row in item["timeline"]:
            fr = [frames[i] for i in row.get("frames", []) if i in frames]
            pic = " ".join(f"[#{f['index']}]({_rel(f['path'], out)})" for f in fr)
            cell = lambda s: (s or "").replace("|", "\\|").replace("\n", " / ")
            md.append(f"| {row['timecode']} | {pic} | {cell(row['speech'])} | "
                      f"{cell(' // '.join(row['onscreen_text']))} |")
        md.append("")
    if item.get("images"):
        md += ["## Images", ""]
        for im in item["images"]:
            md += [f"### {Path(im['path']).name}", "",
                   f"![]({_rel(im['path'], out)})", ""]
            if im.get("ocr", {}).get("text"):
                md += ["```text", im["ocr"]["text"], "```", ""]
    if tr:
        md += ["## Transcript", ""]
        md += [f"**[{ts(s['start'])}]** {s['text']}  " for s in tr["segments"]]
        md.append("")
    md += ["## Files", ""] + [f"- `{_rel(f, out)}`" for f in item.get("files", [])]
    md_text = "\n".join(md) + "\n"

    txt = [item["title"], "=" * len(item["title"])]
    txt += [f"{k}: {v}" for k, v in meta if v]
    txt += ["", "ANALYSIS", ANALYSIS_START, "(not written yet)", ANALYSIS_END, ""]
    if item.get("timeline"):
        txt.append("TIMELINE")
        for row in item["timeline"]:
            txt.append(f"[{row['timecode']}] frames {row.get('frames')}")
            if row["speech"]:
                txt.append(f"  speech: {row['speech']}")
            for o in row["onscreen_text"]:
                txt.append("  screen: " + o.replace("\n", " / "))
        txt.append("")
    for im in item.get("images", []):
        txt += [f"IMAGE {Path(im['path']).name}", im.get("ocr", {}).get("text", ""), ""]
    return md_text, "\n".join(txt) + "\n"


def render_brief(item, out):
    vis = item.get("vision") or {}
    lines = [
        f"# Brief for Claude: {item['title']}", "",
        "Read `analysis.json` (full data) and look at the contact sheets / "
        "frames below. Then write `analysis.md` in this folder with these "
        "sections, grounded only in what the transcript, on-screen text and "
        "frames show (quote timestamps like [mm:ss]):", "",
        "1. **Summary** (3-6 sentences, in the content's language unless asked otherwise)",
        "2. **Key points** with timestamps",
        "3. **Structured notes** (topics → details; people, places, numbers, dates)",
        "4. **Visual observations** (what the frames show that speech does not)",
        "5. **Actionable insights / next steps**",
        "6. **Uncertainties** (low-confidence OCR or speech, gaps)", "",
        "Then run: `python3 <skill>/scripts/media_intel.py attach-analysis "
        f"{out}` to merge it into report.md, report.txt and analysis.json.", "",
        "## Facts",
        f"- kind: {item['kind']}; duration: {item.get('probe', {}).get('duration')}",
        f"- keywords: {', '.join(item.get('keywords', []))}",
    ]
    tr = item.get("transcript")
    if tr:
        lines.append(f"- spoken language: {tr['language']} "
                     f"(p={tr['language_probability']}), {len(tr['segments'])} segments")
    if vis.get("contact_sheets"):
        lines += ["", "## Contact sheets"] + [f"- {s}" for s in vis["contact_sheets"]]
    if item.get("timeline"):
        lines += ["", "## Timeline (condensed)"]
        for row in item["timeline"]:
            s = row["speech"][:400]
            o = " // ".join(row["onscreen_text"])[:300].replace("\n", " / ")
            lines.append(f"- [{row['timecode']}] frames {row.get('frames')}"
                         + (f" — speech: {s}" if s else "")
                         + (f" — screen: {o}" if o else ""))
    for im in item.get("images", []):
        lines.append(f"- image {im['path']}: "
                     + (im.get("ocr", {}).get("text", "")[:300].replace("\n", " / ")
                        or "(no text)"))
    return "\n".join(lines) + "\n"


def attach_analysis(out_dir, analysis_path=None):
    """Merge Claude's analysis.md into report.md, report.txt and analysis.json."""
    out = Path(out_dir)
    src = Path(analysis_path) if analysis_path else out / "analysis.md"
    text = src.read_text(encoding="utf-8").strip()
    for name in ("report.md", "report.txt"):
        p = out / name
        s = p.read_text(encoding="utf-8")
        a, b = s.find(ANALYSIS_START), s.find(ANALYSIS_END)
        if a < 0 or b < 0:
            raise ValueError(f"analysis markers missing in {p}")
        p.write_text(s[:a + len(ANALYSIS_START)] + "\n" + text + "\n" + s[b:],
                     encoding="utf-8")
    j = out / "analysis.json"
    data = json.loads(j.read_text(encoding="utf-8"))
    data["claude_analysis"] = text
    j.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return [out / "report.md", out / "report.txt", j]
