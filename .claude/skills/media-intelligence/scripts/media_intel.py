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
def _err(e):
    log("[error] " + json.dumps(e.to_dict(), ensure_ascii=False))
    return e.to_dict()


def _versions():
    out = {}
    for mod in ("faster_whisper", "cv2", "pytesseract"):
        try:
            out[mod] = getattr(__import__(mod), "__version__", "?")
        except Exception:  # noqa: BLE001
            out[mod] = None
    return out


def process_item(it, out_root, args, hw, used, cache):
    from mi import report, state

    src = it["source"]
    title = (src.get("title") or src.get("description", "")[:80].strip()
             if src.get("downloader") != "gallery-dl" else
             src.get("title") or src.get("filename")) or Path(it["path"]).stem
    base = slug(src.get("filename") if src.get("downloader") == "gallery-dl"
                and src.get("filename") else Path(it["path"]).stem, 48)
    name = f"{base}-{it['sha256'][:8]}"          # stable across runs → resumable
    while name in used:
        name += "_"
    used.add(name)
    out = Path(out_root) / name
    stages = out / "stages"
    stages.mkdir(parents=True, exist_ok=True)
    st = state.ItemState(out, it["sha256"])
    if args.force:                               # recompute every stage
        st.data["stages"], st.data["complete"] = {}, False
    item = {"title": title, "kind": it["kind"], "path": str(it["path"]),
            "out_dir": str(out), "source": src, "probe": it["probe"],
            "source_sha256": it["sha256"],
            "hardware": {k: hw[k] for k in ("cpu_threads", "device", "compute_type")},
            "timings": {}, "resumed_stages": [], "cache_hits": []}
    log(f"\n=== {title} [{it['kind']}] → {out}")
    has_audio = bool(it["probe"].get("audio"))
    vers = _versions()

    # ---- transcript (resumable + cross-run cache)
    if it["kind"] in ("video", "audio") and has_audio and not args.no_transcribe:
        params = {"model": args.model, "language": args.language,
                  "prefer": args.prefer, "beam": args.beam_size,
                  "faster_whisper": vers["faster_whisper"]}
        f = stages / "transcript.json"
        t0 = time.time()
        if st.done("transcript", params, [f]):
            item["transcript"] = state.read_json(f)
            item["resumed_stages"].append("transcript")
        else:
            key = it["sha256"][:32] + "-" + state.params_key(params)
            tr = cache.get("transcript", key)
            if tr is not None:
                item["cache_hits"].append("transcript")
            else:
                from mi import transcribe as T
                wav = T.extract_audio(it["path"], out / "audio_16k.wav")
                tr = T.transcribe(T.load_model(hw, args.model), wav, args.language,
                                  args.prefer, args.beam_size)
                if not args.keep_audio:
                    wav.unlink(missing_ok=True)
                cache.put("transcript", key, tr)
            item["transcript"] = tr
            state.write_json(f, tr)
            st.mark("transcript", params)
        item["timings"]["transcription"] = round(time.time() - t0, 2)
        tr = item["transcript"]
        if tr:
            how = ("resumed" if "transcript" in item["resumed_stages"] else
                   "cached" if "transcript" in item["cache_hits"] else
                   f"RTF {tr['real_time_factor']}")
            log(f"[whisper] {tr['language']} ({tr['language_probability']:.2f}), "
                f"{len(tr['segments'])} segments, {how}")

    # ---- scenes / frames (resumable)
    if it["kind"] == "video" and not args.no_frames:
        from mi import vision
        params = {k: getattr(args, k) for k in ("sample_fps", "scene_threshold",
                                                "min_scene", "max_gap", "max_frames",
                                                "drift")}
        params["opencv"] = vers["cv2"]
        f = stages / "vision.json"
        prev = state.read_json(f) or {}
        frame_files = [fr["path"] for fr in prev.get("frames", [])]
        t0 = time.time()
        if st.done("vision", params, [f] + frame_files):
            item["vision"] = prev
            item["resumed_stages"].append("vision")
            log(f"[vision] resumed: {len(prev['frames'])} frame(s)")
        else:
            item["vision"] = vision.analyze_video(
                it["path"], out, sample_fps=args.sample_fps,
                threshold=args.scene_threshold, min_scene=args.min_scene,
                max_gap=args.max_gap, max_frames=args.max_frames, title=title,
                drift=args.drift)
            state.write_json(f, item["vision"])
            st.mark("vision", params)
        item["timings"]["frames"] = round(time.time() - t0, 2)

    # ---- OCR (resumable + per-image cache)
    if not args.no_ocr and (item.get("vision") or it["kind"] == "image"):
        from mi import ocr
        params = {"langs": args.ocr_langs, "min_conf": args.ocr_min_conf,
                  "vision": (st.data["stages"].get("vision") or {}).get("params")}
        f = stages / "ocr.json"
        t0 = time.time()
        if st.done("ocr", params, [f]):
            saved = state.read_json(f)
            item["ocr_spans"], item["images"] = saved["spans"], saved["images"]
            for fr, o in zip(item.get("vision", {}).get("frames", []), saved["frames"]):
                fr["ocr"] = o
            item["resumed_stages"].append("ocr")
        else:
            item["images"] = []
            if item.get("vision"):
                v = item["vision"]
                item["ocr_spans"] = ocr.ocr_frames(v["frames"], args.ocr_langs,
                                                   args.ocr_min_conf, cache=cache)
                for sp in item["ocr_spans"]:   # text stays up until its scene ends
                    last = v["frames"][sp["frames"][-1]]
                    sp["end"] = max(sp["end"], v["scenes"][last["scene"]]["end"])
            if it["kind"] == "image":
                item["images"] = [{"index": 0, "path": str(it["path"]),
                                   "ocr": ocr.ocr_cached(it["path"], args.ocr_langs,
                                                         args.ocr_min_conf, cache)}]
            state.write_json(f, {"spans": item.get("ocr_spans", []),
                                 "images": item["images"],
                                 "frames": [fr.get("ocr") for fr in
                                            item.get("vision", {}).get("frames", [])]})
            st.mark("ocr", params)
        item["timings"]["ocr"] = round(time.time() - t0, 2)
    elif it["kind"] == "image":
        item["images"] = [{"index": 0, "path": str(it["path"])}]

    # ---- the original must be byte-for-byte unchanged
    after = state.sha256_file(it["path"])
    item["original_unmodified"] = after == it["sha256"]
    if not item["original_unmodified"]:
        raise state.MIError("verify", "original_modified",
                            f"{it['path']} changed during processing",
                            "Report this as a bug.", input=str(it["path"]))

    files = report.write_outputs(item, out)
    st.set_complete(True)
    extra = []
    if item["resumed_stages"]:
        extra.append("resumed " + ",".join(item["resumed_stages"]))
    if item["cache_hits"]:
        extra.append("cache " + ",".join(item["cache_hits"]))
    log(f"[done] {len(files)} files in {out}" + (f" ({'; '.join(extra)})" if extra else ""))
    return item


def cmd_run(args):
    from mi import state

    hw = hardware.detect()
    log("[hw] " + hardware.describe(hw))
    out_root = Path(args.out)
    out_root.mkdir(parents=True, exist_ok=True)
    errors = []
    pre = state.preflight(need_asr=not args.no_transcribe, need_vision=not args.no_frames,
                          need_ocr=not args.no_ocr,
                          need_download=any(acquire.is_url(i) for i in args.inputs),
                          model=args.model, ocr_langs=args.ocr_langs)
    fatal = [e for e in pre if e.code == "dependency_missing"]
    for e in pre:
        errors.append(_err(e))
    if fatal:
        state.write_json(out_root / "errors.json", errors)
        return 3
    cache = state.Cache(enabled=not args.no_cache)
    items, coll_errs = acquire.collect(args.inputs, args.library, args.cookies,
                                       args.downloader, args.playlist, args.retries,
                                       args.timeout, args.refresh)
    errors += [_err(e) for e in coll_errs]
    index, used, done_by_sha = [], set(), {}
    for it in items:
        if it.get("duplicate_of"):
            first = done_by_sha.get(it["sha256"], {})
            log(f"[duplicate] {it['path']} has the same content as {it['duplicate_of']}")
            index.append({"title": Path(it["path"]).name, "status": "duplicate",
                          "input": it.get("input"), "path": str(it["path"]),
                          "duplicate_of": it["duplicate_of"],
                          "out_dir": first.get("out_dir")})
            continue
        try:
            r = process_item(it, out_root, args, hw, used, cache)
            entry = {"title": r["title"], "status": "ok", "kind": r["kind"],
                     "input": it.get("input"), "out_dir": r["out_dir"],
                     "report": str(Path(r["out_dir"]) / "report.md"),
                     "brief": str(Path(r["out_dir"]) / "claude_brief.md"),
                     "sha256": it["sha256"],
                     "language": (r.get("transcript") or {}).get("language"),
                     "scenes": len((r.get("vision") or {}).get("scenes", [])),
                     "resumed_stages": r["resumed_stages"],
                     "cache_hits": r["cache_hits"],
                     "original_unmodified": r["original_unmodified"],
                     "timings": r["timings"]}
            if it["source"].get("duplicate_of"):
                entry["library_duplicate_of"] = it["source"]["duplicate_of"]
            done_by_sha[it["sha256"]] = entry
            index.append(entry)
        except Exception as e:  # noqa: BLE001 - keep going
            err = state.classify(e, "process", str(it["path"]))
            errors.append(_err(err))
            index.append({"title": Path(it["path"]).name, "status": "error",
                          "input": it.get("input"), "error": err.to_dict()})
    for e in errors:
        if e.get("input") and not any(i.get("input") == e["input"] for i in index):
            index.append({"title": e["input"], "status": "error",
                          "input": e["input"], "error": e})
    state.write_json(out_root / "index.json", index, make_portable=True)
    state.write_json(out_root / "errors.json", errors, make_portable=True)
    md = ["# media-intelligence run", ""]
    for r in index:
        if r["status"] == "ok":
            md.append(f"- [{r['title']}]({Path(r['report']).relative_to(out_root)}) — "
                      f"{r['kind']}, lang {r['language']}, scenes {r['scenes']}")
        elif r["status"] == "duplicate":
            md.append(f"- {r['title']} — duplicate of {r['duplicate_of']}")
        else:
            md.append(f"- {r['title']} — **error** `{r['error']['code']}`: "
                      f"{r['error'].get('hint') or r['error']['message'][:120]}")
    (out_root / "index.md").write_text(state.portable("\n".join(md) + "\n"),
                                       encoding="utf-8")
    log(f"[cache] hits {cache.hits}, misses {cache.misses}")
    print(json.dumps(state.portable(index), ensure_ascii=False, indent=2))
    failed = [r for r in index if r["status"] == "error"]
    return 2 if failed else 0


# ------------------------------------------------------- sub-commands ---
def cmd_download(args):
    from mi import state
    rc = 0
    for url in args.urls:
        try:
            for p, meta in acquire.download(url, args.library, args.cookies,
                                            args.downloader, args.playlist,
                                            args.retries, args.timeout, args.refresh):
                dup = f"\tduplicate_of={meta['duplicate_of']}" if meta.get("duplicate_of") else ""
                print(f"{p}{dup}")
        except Exception as e:  # noqa: BLE001
            _err(state.classify(e, "download", url))
            rc = 2
    return rc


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


def _ytdlp_js():
    """Which JS runtimes yt-dlp itself detects, and the yt-dlp-ejs version."""
    res = {"runtimes": [], "ejs": None}
    try:
        import yt_dlp
        with yt_dlp.YoutubeDL({"quiet": True}) as ydl:
            rts = ydl._js_runtimes
            res["runtimes"] = [f"{name}-{rt.info.version}" for name, rt in rts.items()
                               if rt.info]
    except Exception as e:  # noqa: BLE001
        res["error"] = str(e)[:200]
    try:
        from yt_dlp_ejs import _version
        res["ejs"] = getattr(_version, "version", None) or getattr(
            _version, "__version__", "installed")
    except Exception:  # noqa: BLE001
        pass
    return res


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
    rep["yt_dlp_js"] = _ytdlp_js()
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
    if not rep["yt_dlp_js"]["runtimes"]:
        missing.append("JS runtime for yt-dlp (deno)")
    if not rep["yt_dlp_js"]["ejs"]:
        missing.append("yt-dlp-ejs")
    if not rep["whisper_model"]:
        missing.append(f"whisper model '{args.model}' (not cached)")
    log("[doctor] " + ("OK" if not missing else "missing: " + ", ".join(missing)))
    js = rep["yt_dlp_js"]
    log(f"[doctor] yt-dlp JS runtimes: {', '.join(js['runtimes']) or 'none'}; "
        f"yt-dlp-ejs: {js['ejs'] or 'missing'}"
        + ("" if js["runtimes"] and js["ejs"] else
           " (YouTube needs both; run setup.sh)"))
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
        p.add_argument("--retries", type=int, default=3,
                       help="retry limit per request (exponential back-off, max 30 s)")
        p.add_argument("--timeout", type=float, default=30, help="network timeout (s)")
        p.add_argument("--refresh", action="store_true",
                       help="download again even if the URL is in the library")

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
    p.add_argument("--force", action="store_true",
                   help="ignore saved stage state and recompute everything")
    p.add_argument("--no-cache", action="store_true",
                   help="do not read or write the transcript/OCR cache")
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
