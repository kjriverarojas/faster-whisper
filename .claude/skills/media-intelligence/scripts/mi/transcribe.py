"""Audio extraction (FFmpeg) and transcription (faster-whisper).

CPU: INT8 quantization, all available threads. GPU: CUDA float16.
Automatic language detection (optionally restricted, e.g. es,en), word
timestamps and Silero VAD are always on.
"""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

DEFAULT_MODEL = os.environ.get("WHISPER_MODEL", "small")
_MODELS = {}


def log(msg):
    print(msg, file=sys.stderr, flush=True)


def extract_audio(src, dst):
    """16 kHz mono 16-bit WAV, the format Whisper works in."""
    subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
                    "-y", "-i", str(src), "-vn", "-ac", "1", "-ar", "16000",
                    "-c:a", "pcm_s16le", str(dst)], check=True)
    return Path(dst)


def load_model(hw, name=DEFAULT_MODEL):
    key = (name, hw["device"], hw["compute_type"])
    if key not in _MODELS:
        from faster_whisper import WhisperModel
        t0 = time.time()
        _MODELS[key] = WhisperModel(name, device=hw["device"],
                                    compute_type=hw["compute_type"],
                                    cpu_threads=hw["cpu_threads"])
        log(f"[whisper] model {name} loaded on {hw['device']}/"
            f"{hw['compute_type']} in {time.time() - t0:.1f}s")
    return _MODELS[key]


def transcribe(model, wav, language="auto", prefer="", beam_size=5):
    from faster_whisper.audio import decode_audio

    lang = None if language in (None, "", "auto") else language
    detection = None
    if lang is None:
        audio = decode_audio(str(wav), sampling_rate=16000)
        if len(audio) < 1600:  # < 0.1 s: nothing to detect
            return None
        det, prob, all_probs = model.detect_language(
            audio, vad_filter=True, language_detection_segments=3)
        probs = dict(all_probs)
        detection = {"detected": det, "probability": round(prob, 4),
                     "es": round(probs.get("es", 0.0), 4),
                     "en": round(probs.get("en", 0.0), 4)}
        lang = det
        pref = [l.strip() for l in (prefer or "").split(",") if l.strip()]
        if pref and det not in pref:
            lang = max(pref, key=lambda l: probs.get(l, 0.0))
            detection["restricted_to"] = pref
        detection["used"] = lang
    t0 = time.time()
    segments, info = model.transcribe(
        str(wav), language=lang, task="transcribe", beam_size=beam_size,
        word_timestamps=True, vad_filter=True,
        vad_parameters={"min_silence_duration_ms": 500},
        condition_on_previous_text=False)
    segs = []
    for s in segments:
        segs.append({
            "id": s.id, "start": round(s.start, 3), "end": round(s.end, 3),
            "text": s.text.strip(),
            "avg_logprob": round(s.avg_logprob, 4),
            "no_speech_prob": round(s.no_speech_prob, 4),
            "words": [{"start": round(w.start, 3), "end": round(w.end, 3),
                       "word": w.word.strip(),
                       "probability": round(w.probability, 4)}
                      for w in (s.words or [])],
        })
    elapsed = time.time() - t0
    return {
        "language": info.language,
        "language_probability": round(info.language_probability, 4),
        "language_detection": detection,
        "duration": round(info.duration, 3),
        "duration_after_vad": round(info.duration_after_vad, 3),
        "transcription_seconds": round(elapsed, 2),
        "real_time_factor": round(elapsed / max(info.duration, 1e-6), 3),
        "segments": segs,
    }


# -------------------------------------------------------------- writers ---
def ts(seconds, sep="."):
    ms = int(round(max(seconds, 0) * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}{sep}{ms:03d}"


def write_srt(cues, path):
    out = []
    for i, c in enumerate(cues, 1):
        out += [str(i), f"{ts(c['start'], ',')} --> {ts(c['end'], ',')}",
                c["text"].strip(), ""]
    Path(path).write_text("\n".join(out), encoding="utf-8")


def write_vtt(cues, path):
    out = ["WEBVTT", ""]
    for c in cues:
        out += [f"{ts(c['start'])} --> {ts(c['end'])}", c["text"].strip(), ""]
    Path(path).write_text("\n".join(out), encoding="utf-8")


def write_transcript_files(result, base):
    base = Path(base)
    segs = result["segments"]
    base.with_suffix(".txt").write_text(
        "\n".join(s["text"] for s in segs) + "\n", encoding="utf-8")
    base.with_suffix(".json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    write_srt(segs, base.with_suffix(".srt"))
    write_vtt(segs, base.with_suffix(".vtt"))
    return [base.with_suffix(e) for e in (".txt", ".json", ".srt", ".vtt")]
