#!/usr/bin/env python3
"""Download authorized media with yt-dlp, extract audio with FFmpeg and
transcribe it with faster-whisper.

    media_transcribe.py URL_OR_FILE [URL_OR_FILE ...] [options]

Only use this on content you own or are permitted to download.

Each input produces <out>/<name>.{txt,json,srt,vtt} (pick with --formats).
The device is chosen from the detected hardware: CUDA with float16 when a
compatible GPU is present, otherwise CPU with INT8 quantization.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

DEFAULT_MODEL = os.environ.get("WHISPER_MODEL", "small")
FORMATS = ("txt", "json", "srt", "vtt")


# --------------------------------------------------------------------------
# Hardware detection
# --------------------------------------------------------------------------
def _cpu_count():
    try:
        n = len(os.sched_getaffinity(0))
    except AttributeError:
        n = os.cpu_count() or 1
    try:  # cgroup v2 CPU quota
        quota, period = Path("/sys/fs/cgroup/cpu.max").read_text().split()
        if quota != "max":
            n = min(n, max(1, int(int(quota) / int(period))))
    except (OSError, ValueError):
        pass
    return n


def _ram_bytes():
    total = avail = None
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal:"):
                total = int(line.split()[1]) * 1024
            elif line.startswith("MemAvailable:"):
                avail = int(line.split()[1]) * 1024
    except OSError:
        pass
    try:  # cgroup v2 memory limit
        lim = Path("/sys/fs/cgroup/memory.max").read_text().strip()
        if lim != "max" and total:
            total = min(total, int(lim))
    except (OSError, ValueError):
        pass
    return total, avail


def detect_hardware():
    import ctranslate2

    info = {"cpu_threads": _cpu_count(), "cpu_model": None, "gpus": []}
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                info["cpu_model"] = line.split(":", 1)[1].strip()
                break
    except OSError:
        pass
    info["ram_total_bytes"], info["ram_available_bytes"] = _ram_bytes()

    try:
        n_gpu = ctranslate2.get_cuda_device_count()
    except Exception:
        n_gpu = 0
    if n_gpu and shutil.which("nvidia-smi"):
        try:
            out = subprocess.run(
                ["nvidia-smi", "--query-gpu=name,memory.total",
                 "--format=csv,noheader"],
                capture_output=True, text=True, timeout=10).stdout
            info["gpus"] = [l.strip() for l in out.splitlines() if l.strip()]
        except Exception:
            info["gpus"] = ["cuda"] * n_gpu
    elif n_gpu:
        info["gpus"] = ["cuda"] * n_gpu

    if n_gpu and "float16" in ctranslate2.get_supported_compute_types("cuda"):
        info["device"], info["compute_type"] = "cuda", "float16"
    elif n_gpu:
        info["device"], info["compute_type"] = "cuda", "int8_float32"
    else:
        info["device"], info["compute_type"] = "cpu", "int8"
    return info


# --------------------------------------------------------------------------
# Download + audio extraction
# --------------------------------------------------------------------------
def download(url, workdir, cookies=None):
    import yt_dlp

    opts = {
        "format": "bestaudio/best",
        "outtmpl": str(workdir / "%(title).80B-%(id)s.%(ext)s"),
        "restrictfilenames": True,
        "noplaylist": True,
        "quiet": True,
        "noprogress": True,
        "no_warnings": False,
    }
    if cookies:
        opts["cookiefile"] = cookies
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
        path = Path(ydl.prepare_filename(info))
    meta = {k: info.get(k) for k in
            ("id", "title", "uploader", "webpage_url", "extractor", "duration",
             "license")}
    return path, meta


def extract_audio(src, dst):
    """16 kHz mono 16-bit WAV, the format Whisper works in."""
    cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
           "-i", str(src), "-vn", "-ac", "1", "-ar", "16000",
           "-c:a", "pcm_s16le", str(dst)]
    subprocess.run(cmd, check=True)
    return dst


# --------------------------------------------------------------------------
# Writers
# --------------------------------------------------------------------------
def _ts(seconds, sep):
    ms = int(round(seconds * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}{sep}{ms:03d}"


def write_outputs(result, base, formats):
    written = []
    segs = result["segments"]
    if "txt" in formats:
        p = base.with_suffix(".txt")
        p.write_text("\n".join(s["text"].strip() for s in segs) + "\n",
                     encoding="utf-8")
        written.append(p)
    if "json" in formats:
        p = base.with_suffix(".json")
        p.write_text(json.dumps(result, ensure_ascii=False, indent=2),
                     encoding="utf-8")
        written.append(p)
    if "srt" in formats:
        p = base.with_suffix(".srt")
        lines = []
        for i, s in enumerate(segs, 1):
            lines += [str(i), f"{_ts(s['start'], ',')} --> {_ts(s['end'], ',')}",
                      s["text"].strip(), ""]
        p.write_text("\n".join(lines), encoding="utf-8")
        written.append(p)
    if "vtt" in formats:
        p = base.with_suffix(".vtt")
        lines = ["WEBVTT", ""]
        for s in segs:
            lines += [f"{_ts(s['start'], '.')} --> {_ts(s['end'], '.')}",
                      s["text"].strip(), ""]
        p.write_text("\n".join(lines), encoding="utf-8")
        written.append(p)
    return written


# --------------------------------------------------------------------------
# Transcription
# --------------------------------------------------------------------------
def transcribe(model, wav, args):
    from faster_whisper.audio import decode_audio

    language = None if args.language in (None, "auto") else args.language
    detection = None
    if language is None:
        audio = decode_audio(str(wav), sampling_rate=16000)
        lang, prob, all_probs = model.detect_language(
            audio, vad_filter=True, language_detection_segments=3)
        probs = dict(all_probs)
        detection = {"detected": lang, "probability": round(prob, 4),
                     "es": round(probs.get("es", 0.0), 4),
                     "en": round(probs.get("en", 0.0), 4)}
        language = lang
        if args.prefer:
            # Restrict the choice to the preferred languages (e.g. es,en).
            pref = [l.strip() for l in args.prefer.split(",") if l.strip()]
            if lang not in pref:
                language = max(pref, key=lambda l: probs.get(l, 0.0))
                detection["restricted_to"] = pref
        detection["used"] = language

    segments, info = model.transcribe(
        str(wav),
        language=language,
        task="transcribe",
        beam_size=args.beam_size,
        word_timestamps=True,
        vad_filter=True,
        vad_parameters={"min_silence_duration_ms": 500},
        condition_on_previous_text=False,
    )
    out = []
    for s in segments:
        out.append({
            "id": s.id, "start": round(s.start, 3), "end": round(s.end, 3),
            "text": s.text.strip(),
            "avg_logprob": round(s.avg_logprob, 4),
            "no_speech_prob": round(s.no_speech_prob, 4),
            "words": [{"start": round(w.start, 3), "end": round(w.end, 3),
                       "word": w.word, "probability": round(w.probability, 4)}
                      for w in (s.words or [])],
        })
    return {
        "language": info.language,
        "language_probability": round(info.language_probability, 4),
        "language_detection": detection,
        "duration": round(info.duration, 3),
        "duration_after_vad": round(info.duration_after_vad, 3),
        "segments": out,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("inputs", nargs="*", help="URLs or local media files")
    ap.add_argument("-o", "--out", default="transcripts", help="output folder")
    ap.add_argument("-m", "--model", default=DEFAULT_MODEL,
                    help="model name or path (default: small, multilingual)")
    ap.add_argument("-l", "--language", default="auto",
                    help="language code, or 'auto' (default)")
    ap.add_argument("--prefer", default="",
                    help="with auto detection, restrict the result to these "
                         "languages, e.g. es,en")
    ap.add_argument("-f", "--formats", default=",".join(FORMATS),
                    help="comma list of txt,json,srt,vtt (default: all)")
    ap.add_argument("--beam-size", type=int, default=5)
    ap.add_argument("--device", choices=["auto", "cpu", "cuda"], default="auto")
    ap.add_argument("--compute-type", default="auto")
    ap.add_argument("--cookies", help="cookies.txt for content you have access to")
    ap.add_argument("--keep-media", action="store_true",
                    help="keep the downloaded media and extracted WAV")
    ap.add_argument("--hardware", action="store_true",
                    help="print the detected hardware and exit")
    args = ap.parse_args(argv)

    hw = detect_hardware()
    if args.device != "auto":
        hw["device"] = args.device
        if args.compute_type == "auto":
            hw["compute_type"] = "int8" if args.device == "cpu" else "float16"
    if args.compute_type != "auto":
        hw["compute_type"] = args.compute_type
    gb = lambda b: f"{b / 2**30:.1f} GiB" if b else "?"
    print(f"[hw] CPU: {hw['cpu_model']} ({hw['cpu_threads']} threads) | "
          f"RAM: {gb(hw['ram_total_bytes'])} total, "
          f"{gb(hw['ram_available_bytes'])} free | "
          f"GPU: {', '.join(hw['gpus']) or 'none'} | "
          f"using {hw['device']}/{hw['compute_type']}", file=sys.stderr)
    if args.hardware:
        print(json.dumps(hw, indent=2))
        return 0
    if not args.inputs:
        ap.error("give at least one URL or file")

    formats = [f.strip() for f in args.formats.split(",") if f.strip()]
    bad = set(formats) - set(FORMATS)
    if bad:
        ap.error(f"unknown format(s): {', '.join(sorted(bad))}")

    from faster_whisper import WhisperModel

    t0 = time.time()
    model = WhisperModel(args.model, device=hw["device"],
                         compute_type=hw["compute_type"],
                         cpu_threads=hw["cpu_threads"])
    print(f"[model] {args.model} loaded in {time.time() - t0:.1f}s",
          file=sys.stderr)

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    media_dir = out_dir / "media"
    media_dir.mkdir(exist_ok=True)
    rc = 0
    for item in args.inputs:
        try:
            t0 = time.time()
            if Path(item).exists():
                src, meta = Path(item), {"title": Path(item).stem,
                                         "source": str(Path(item).resolve())}
            else:
                src, meta = download(item, media_dir, args.cookies)
                meta["source"] = item
                print(f"[download] {src.name} ({time.time() - t0:.1f}s)",
                      file=sys.stderr)
            stem = src.stem
            wav = extract_audio(src, media_dir / f"{stem}.16k.wav")
            t1 = time.time()
            result = transcribe(model, wav, args)
            elapsed = time.time() - t1
            result.update({
                "source": meta, "model": args.model,
                "device": hw["device"], "compute_type": hw["compute_type"],
                "transcription_seconds": round(elapsed, 2),
                "real_time_factor": round(elapsed / max(result["duration"], 1e-6), 3),
            })
            files = write_outputs(result, out_dir / stem, formats)
            print(f"[done] {stem}: lang={result['language']} "
                  f"({result['language_probability']:.2f}), "
                  f"{len(result['segments'])} segments, "
                  f"{result['duration']:.1f}s audio in {elapsed:.1f}s "
                  f"(RTF {result['real_time_factor']})", file=sys.stderr)
            for f in files:
                print(f)
            if not args.keep_media:
                wav.unlink(missing_ok=True)
                if src.parent == media_dir:
                    src.unlink(missing_ok=True)
        except Exception as e:  # keep going with the other inputs
            rc = 1
            print(f"[error] {item}: {e}", file=sys.stderr)
    return rc


if __name__ == "__main__":
    sys.exit(main())
