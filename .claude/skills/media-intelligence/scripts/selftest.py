#!/usr/bin/env python3
"""End-to-end self-test with locally generated (authorized) media.

Builds a 3-slide video (Spanish/English text on screen, espeak-ng narration,
hard cuts) and a text image, serves them on 127.0.0.1 so the URL path goes
through yt-dlp / gallery-dl, runs the full pipeline and checks the results.

    selftest.py [WORKDIR]
"""

import functools
import http.server
import json
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
FONT = next((p for p in ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                         "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"]
             if Path(p).exists()), None)

SLIDES = [
    ("es", "Informe trimestral 2026", "Ventas: 1.250 unidades",
     "Bienvenidos al informe trimestral. Este año vendimos mil doscientas "
     "cincuenta unidades."),
    ("en", "Quarterly Roadmap", "Launch date: March 15",
     "Next, the roadmap. We plan to launch the new product on March fifteenth."),
    ("es", "Próximos pasos", "Contratar dos ingenieros",
     "Como próximo paso, vamos a contratar dos ingenieros."),
]
COLORS = ["0x1d3557", "0x2a9d8f", "0x6d214f"]


def run(cmd, **kw):
    return subprocess.run(cmd, check=True, **kw)


def make_media(src):
    src.mkdir(parents=True, exist_ok=True)
    parts = []
    for i, (lang, title, line, speech) in enumerate(SLIDES):
        wav = src / f"s{i}.wav"
        if shutil.which("espeak-ng"):
            run(["espeak-ng", "-v", lang, "-s", "145", "-w", str(wav), speech])
        else:  # no TTS: silent slide
            run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                 "anullsrc=r=22050:cl=mono", "-t", "5", str(wav)])
        dur = float(subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "csv=p=0", str(wav)], capture_output=True, text=True).stdout) + 1.0
        t1, t2 = src / f"s{i}_title.txt", src / f"s{i}_line.txt"
        t1.write_text(title, encoding="utf-8"); t2.write_text(line, encoding="utf-8")
        # textfile= avoids filtergraph escaping (':' would cut the text)
        dt = (f"drawtext=fontfile={FONT}:textfile={t1}:fontsize=64:fontcolor=white:"
              f"x=(w-tw)/2:y=h*0.32,drawtext=fontfile={FONT}:textfile={t2}:"
              f"fontsize=44:fontcolor=0xffe066:x=(w-tw)/2:y=h*0.58")
        part = src / f"s{i}.mp4"
        run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
             f"color=c={COLORS[i]}:s=1280x720:r=25:d={dur:.2f}", "-i", str(wav),
             "-vf", dt, "-af", "apad", "-t", f"{dur:.2f}", "-c:v", "libx264",
             "-pix_fmt", "yuv420p", "-c:a", "aac", "-ar", "44100", str(part)])
        parts.append(part)
    lst = src / "list.txt"
    lst.write_text("".join(f"file '{p.name}'\n" for p in parts))
    video = src / "informe_demo.mp4"
    run(["ffmpeg", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0",
         "-i", str(lst), "-c", "copy", str(video)])
    image = src / "aviso_notice.png"
    i1, i2 = src / "img1.txt", src / "img2.txt"
    i1.write_text("Reunión el lunes 9:00", encoding="utf-8")
    i2.write_text("Meeting room B - bring the report", encoding="utf-8")
    run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
         "color=c=white:s=1000x400", "-frames:v", "1", "-vf",
         f"drawtext=fontfile={FONT}:textfile={i1}:fontsize=48:"
         f"fontcolor=black:x=60:y=110,drawtext=fontfile={FONT}:"
         f"textfile={i2}:fontsize=40:fontcolor=0x333333:"
         f"x=60:y=230", str(image)])
    return video, image


def main():
    work = Path(sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp(prefix="mi-selftest-"))
    src = work / "src"
    video, image = make_media(src)
    handler = functools.partial(http.server.SimpleHTTPRequestHandler,
                                directory=str(src))
    handler.log_message = lambda *a, **k: None
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    out = work / "out"
    cmd = [sys.executable, str(HERE / "media_intel.py"), "run",
           f"{base}/{video.name}", f"{base}/{image.name}",
           "-o", str(out), "--library", str(work / "library"), "--prefer", "es,en"]
    print("$", " ".join(cmd), flush=True)
    res = subprocess.run(cmd)
    srv.shutdown()

    checks = []
    def check(name, ok, detail=""):
        checks.append((name, bool(ok), detail))

    check("pipeline exit code 0", res.returncode == 0, res.returncode)
    index = json.loads((out / "index.json").read_text())
    check("two items processed", len(index) == 2 and all(i["status"] == "ok" for i in index),
          [(i.get("kind"), i["status"]) for i in index])
    vid = next((i for i in index if i.get("kind") == "video"), None)
    img = next((i for i in index if i.get("kind") == "image"), None)
    if vid:
        a = json.loads((Path(vid["out_dir"]).expanduser() / "analysis.json").read_text())
        check("downloaded via yt-dlp into library/yt-dlp/<source>/<date>/",
              "/yt-dlp/" in a["path"], a["path"])
        tr = a.get("transcript") or {}
        check("spoken language detected (es)", tr.get("language") == "es",
              tr.get("language_detection"))
        words = sum(len(s["words"]) for s in tr.get("segments", []))
        check("word timestamps present", words > 20, f"{words} words")
        check("VAD applied", tr.get("duration_after_vad", 0) <= tr.get("duration", 0),
              f"{tr.get('duration')} -> {tr.get('duration_after_vad')}")
        sc = a["vision"]["scenes"]
        check("3 scenes detected", len(sc) == 3, [(s["start"], s["end"]) for s in sc])
        ocr_all = " ".join(s["text"] for s in a.get("ocr_spans", [])).lower()
        for kw in ("trimestral", "1.250", "roadmap", "march 15", "ingenieros"):
            check(f"OCR found '{kw}'", kw in ocr_all)
        row = next((r for r in a["timeline"] if "roadmap" in
                    " ".join(r["onscreen_text"]).lower()), None)
        check("on-screen text and speech share a scene",
              row and "roadmap" in row["speech"].lower(),
              row and row["speech"][:80])
        for f in ("transcript.txt", "transcript.json", "transcript.srt",
                  "transcript.vtt", "onscreen_text.txt", "onscreen_text.md",
                  "onscreen_text.json", "combined.srt", "combined.vtt",
                  "report.md", "report.txt", "claude_brief.md", "analysis.json",
                  "contact_sheet_01.jpg"):
            check(f"output {f}", (Path(vid["out_dir"]).expanduser() / f).exists())
    if img:
        a = json.loads((Path(img["out_dir"]).expanduser() / "analysis.json").read_text())
        check("image downloaded via gallery-dl", "/gallery-dl/" in a["path"], a["path"])
        t = a["images"][0]["ocr"]["text"].lower()
        check("image OCR (Spanish accents + time)", "reunión" in t and "9:00" in t, t.replace("\n", " / "))
        check("image OCR (English)", "meeting room" in t)
    print("\nSELFTEST RESULTS")
    for name, ok, detail in checks:
        print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  [{detail}]" if detail != "" and not ok or name.startswith(("spoken", "3 scenes", "word", "VAD")) else ""))
    failed = [c for c in checks if not c[1]]
    print(f"\n{len(checks) - len(failed)}/{len(checks)} passed; output in {out}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
