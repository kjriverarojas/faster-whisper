---
name: media-intelligence
description: Analyze authorized media end to end. Takes URLs (video, audio, image or gallery pages), local videos, audio files, images or folders; downloads with yt-dlp or gallery-dl, processes with FFmpeg, transcribes with faster-whisper (word timestamps, VAD, es/en auto-detect), extracts scenes, representative frames and contact sheets with OpenCV, reads on-screen text with Tesseract (spa+eng), syncs everything on one timeline, then Claude writes a summary, structured notes and actionable insights. Exports Markdown, TXT, JSON, SRT and VTT. Use when the user asks to transcribe, summarize, analyze, take notes on, or extract text/frames from a video, recording, podcast, screenshot, image or media link.
---

# media-intelligence

Local, free pipeline (no paid APIs): yt-dlp · gallery-dl · FFmpeg ·
faster-whisper · OpenCV · Tesseract, plus your own analysis as the final step.

`SKILL` below means this skill's folder (the directory holding this file),
e.g. `.claude/skills/media-intelligence` in the repo or
`~/.claude/skills/media-intelligence` when installed by the setup script.

## 0. Authorization first

Only process content the user owns, made public under a licence that allows
it, or is otherwise permitted to download and analyse. Do not bypass DRM,
paywalls or logins the user has no right to. If the authorization is unclear,
ask before downloading. Cookies (`--cookies cookies.txt`) only for the
user's own accounts.

## 1. Check the installation (once per session)

```bash
python3 SKILL/scripts/media_intel.py doctor
```

`[doctor] OK` means every tool, the Tesseract `spa`/`eng` data, the
Whisper `small` model, Deno (detected by yt-dlp) and yt-dlp-ejs are present.
If something is missing, run `bash SKILL/setup.sh` (pinned versions from
`requirements.lock`; installs from PyPI, npm and apt; downloads the model).
`run` repeats a quick dependency check itself and stops with exit code 3.

Errors are structured (`[error] {json}` lines, `OUT/errors.json`).
`network_blocked` names the blocked host in `details.host`: tell the user
and ask before requesting a network change (see `docs/NETWORK.md`; media
CDNs of YouTube, Instagram, Facebook, TikTok and Vimeo need wildcards that
only the user can set). `rate_limited`: wait, do not work around it.
`auth_required`: only use `--cookies` for the user's own account.

## 2. Run the pipeline

```bash
python3 SKILL/scripts/media_intel.py run INPUT [INPUT...] -o OUT [options]
```

INPUT can be any mix of URLs, video/audio/image files and folders.
What happens per item (automatically, when applicable):

| Step | Tool | Video | Audio | Image |
| --- | --- | --- | --- | --- |
| download (URLs) | gallery-dl for galleries/image sites/direct images, yt-dlp otherwise; each falls back to the other | ✓ | ✓ | ✓ |
| 16 kHz audio | FFmpeg | ✓ | ✓ | |
| transcript, word timestamps, VAD, language | faster-whisper (CPU INT8 / CUDA fp16) | ✓ | ✓ | |
| scenes, representative frames, contact sheets | FFmpeg + OpenCV | ✓ | | |
| on-screen text | OpenCV + Tesseract spa+eng | ✓ (frames) | | ✓ |
| timeline (speech ↔ frames ↔ text) | report.py | ✓ | ✓ | |

Useful options:

- `--prefer es,en` limit auto language detection to Spanish/English
  (use when the content is known to be one of those). `--language es` forces one.
- `--model small` (default; cached). `medium`/`large-v3` are more accurate
  but must be downloaded and are much slower on CPU.
- `--max-frames 60`, `--scene-threshold 0.35` (lower = more cuts),
  `--max-gap 30` (extra frame every N s in long static scenes),
  `--sample-fps 2` (analysis rate; lower is faster).
- `--no-transcribe`, `--no-frames`, `--no-ocr` to skip steps.
- `--playlist` to take a whole playlist/gallery page (default: one item).
- `--library DIR` download library (default `~/media-library`, organised
  `<tool>/<source>/<YYYY-MM-DD>/`, originals + metadata JSON kept).
- Re-running the same command resumes: URLs already downloaded are not
  fetched again (`--refresh` to force), finished stages are reused
  (`--force` to recompute), and transcripts/OCR come from the cache
  (`--no-cache` to skip). Inputs with identical content are processed once.
- `--retries N` (default 3) and `--timeout S` bound network retries.
- Exit codes: 0 ok, 2 some inputs failed (see `errors.json`), 3 missing
  dependencies.

CPU timing on 4 threads (Small INT8): roughly 0.5-0.7 × real time for
speech, about 1-3 s per frame for OCR. Long videos: suggest `--max-frames`
and `--sample-fps 1`, or run in the background.

Single steps are available too: `download`, `transcribe`, `frames`
(`--every N` for plain extraction), `ocr`. See `--help` on each.

## 3. Analyse (your job)

For each item folder in `OUT/` (listed in `OUT/index.md`):

1. Read `claude_brief.md` (condensed timeline + instructions), then
   `analysis.json` for detail (transcript words, OCR lines with
   confidence, scenes, metadata).
2. Look at the contact sheets (`contact_sheet_NN.jpg`) with the Read tool,
   and individual `frames/*.jpg` where the visuals matter.
3. Write `OUT/<item>/analysis.md` with: **Summary**, **Key points** (with
   [mm:ss]), **Structured notes**, **Visual observations**, **Actionable
   insights / next steps**, **Uncertainties**. Ground every claim in the
   transcript, OCR or frames. When speech and on-screen text disagree
   (e.g. numbers), say so and prefer the clearer source, flagging it.
   Write in the content's language unless the user asked otherwise.
4. Merge it into the reports:
   ```bash
   python3 SKILL/scripts/media_intel.py attach-analysis OUT/<item>
   ```
5. Reply to the user with the summary and the paths of `report.md`,
   transcript files and contact sheets. Report what could not be done
   (blocked hosts, no audio, low OCR confidence).

## Outputs per item

`report.md`, `report.txt`, `analysis.json`, `claude_brief.md`,
`transcript.{txt,json,srt,vtt}`, `onscreen_text.{txt,md,json,vtt}`,
`combined.{srt,vtt}` (speech + `[on screen]` cues), `frames/`,
`contact_sheet_NN.jpg`, and after step 3 `analysis.md`.

## Verify

`cd SKILL && python3 -m pytest tests` runs 20 regression tests, including
the end-to-end self-test (`scripts/selftest.py`, 30 checks). See
`docs/README.md` for details and limitations.
