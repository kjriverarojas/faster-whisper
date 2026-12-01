# media-intelligence — documentation

A local, free (no paid APIs) workflow that turns authorized media into
synchronized transcripts, frames, on-screen text and reports that Claude
then analyses. `SKILL.md` is the short operating guide for Claude; this file
explains how it works.

## Components

| Layer | Tool | Notes |
| --- | --- | --- |
| Download (video/audio sites, direct media) | yt-dlp (+ yt-dlp-ejs, Deno for YouTube challenges) | best quality `bv*+ba/b`, merged by FFmpeg without re-encoding; `.info.json`, thumbnail and es/en subtitles kept |
| Download (images, galleries, social/image sites) | gallery-dl | `config/gallery-dl.json`: originals, `.json` metadata sidecar per file, file mtime = publication date, yt-dlp as gallery-dl's video backend |
| Audio/video processing | FFmpeg / ffprobe | probing, 16 kHz mono WAV, low-res analysis stream, accurate frame grabs |
| Speech | faster-whisper (CTranslate2) | Small multilingual model; CPU INT8 or CUDA float16; VAD, word timestamps, language detection (optionally restricted to `es,en`) |
| Vision | OpenCV (headless) | scene cuts + drift segments, sharpest non-dark frame per segment, duplicates, contact sheets |
| OCR | Tesseract 5 + pytesseract | `spa+eng`, OpenCV preprocessing (upscale, denoise, Otsu/adaptive, inverted text) |
| Synchronisation & export | `scripts/mi/report.py` | timeline, keywords, reports, subtitles |
| Analysis | Claude (the agent running the skill) | reads `claude_brief.md`, `analysis.json`, contact sheets; writes `analysis.md` |

## Layout

```
media-intelligence/
  SKILL.md                 how Claude uses the skill
  setup.sh                 idempotent, pinned installer (also the environment setup script)
  requirements.lock        exact Python package versions verified together
  pytest.ini, tests/       regression tests (python3 -m pytest tests)
  config/gallery-dl.json   gallery-dl settings (copied to ~/.config/gallery-dl/)
  docs/README.md           this file
  docs/NETWORK.md          hosts each source needs
  scripts/media_intel.py   CLI: run, download, transcribe, frames, ocr, attach-analysis, doctor
  scripts/selftest.py      end-to-end test with generated media
  scripts/mi/hardware.py   CPU/RAM/GPU detection → device/compute type
  scripts/mi/acquire.py    URL/file intake, downloaders, library, ffprobe classification
  scripts/mi/transcribe.py FFmpeg audio + faster-whisper + TXT/JSON/SRT/VTT writers
  scripts/mi/vision.py     scenes, frames, contact sheets
  scripts/mi/ocr.py        OCR + TXT/Markdown/JSON writers
  scripts/mi/report.py     timeline, reports, Claude brief, attach-analysis
  scripts/mi/state.py      hashing, cache, resumable state, structured errors, preflight
```

After `setup.sh`, the skill is also installed at
`~/.claude/skills/media-intelligence`, with the commands `media-intel`
(this CLI) and `media-transcribe` (the standalone transcription pipeline).

## Persistent setup (cloud environment)

The environment's setup script is `setup.sh` with one extra line at the top,
`SKILL_REV=<commit>`. Cloud environments reuse a saved container while the
setup script stays the same, so a skill update only reaches new sessions when
the script changes. Pinning the commit makes every update change the script,
and the installed version is always known. To roll out an update: push it,
then set `SKILL_REV` in the environment's setup script to the new commit.

## Download library

```
~/media-library/yt-dlp/<Extractor>/<YYYY-MM-DD>/<title> [<id>].<ext>  + .info.json, thumbnail, subtitles
~/media-library/gallery-dl/<category>/<YYYY-MM-DD>/<file>             + <file>.json
```

The date is the publication date when the site provides one, otherwise the
download date. gallery-dl files whose date only appears in the per-file
metadata are moved into the right date folder after download. Files are
stored exactly as served. Single-file downloads are byte-identical to the
original, and separate video and audio streams are merged without
re-encoding. `skip` avoids downloading the same file twice.

## Reliability features

| Feature | How it works |
| --- | --- |
| Dependency check | `run` first checks FFmpeg, the Python modules, Tesseract languages and the Whisper model (no model loading). Missing pieces stop the run with exit code 3 and `errors.json`. `doctor` also checks Deno and that yt-dlp detects it, and yt-dlp-ejs. |
| Structured errors | Every failure becomes `{stage, code, message, hint, retriable, input, details}`: `network_blocked` (with the host), `rate_limited`, `auth_required`, `geo_or_drm`, `not_found`, `unsupported`, `timeout`, `network_error`, `dependency_missing`, `model_missing`, `original_modified`, `internal_error`. Errors are printed as `[error] {json}` lines, collected in `OUT/errors.json` and listed in `index.json`. One failing input never stops the others. Exit codes: 0 = all ok, 2 = some inputs failed, 3 = missing dependencies. |
| Retry limits | `--retries N` (default 3) bounds yt-dlp's HTTP, fragment, extractor and file-access retries (exponential back-off, at most 30 s per wait) and gallery-dl's retries. `--timeout` sets the socket timeout. A gallery-dl process is stopped after 30 min. |
| Download cache | `<library>/.mi-url-index.json` maps each URL to its files. The same URL is served from the library without network access unless `--refresh` is given. Cached files are re-hashed first: a copy that changed is moved aside to `<name>.changed-<hash8>` (never deleted), and the URL is downloaded again. Interrupted downloads resume from their `.part` files, and existing files are never overwritten. |
| Duplicate detection | `<library>/.mi-hash-index.json` maps SHA-256 → first file. A new download with known content is flagged `duplicate_of`. In a run, inputs with identical content are processed once; the others appear in `index.json` as `"status": "duplicate"`. |
| Processing cache | `~/.cache/media-intelligence` (`MI_CACHE`) stores transcripts by (media hash, model, language options) and OCR results by (frame/image hash, languages, confidence, Tesseract version). `--no-cache` disables it. |
| Resumable processing | Each item folder is named `<title>-<hash8>` and has `state.json` plus `stages/{transcript,vision,ocr}.json`, written atomically as soon as each stage finishes. A re-run skips stages whose input hash, parameters and files are unchanged. `--force` recomputes everything. |
| Originals unmodified | Inputs are only opened for reading. The SHA-256 is computed before and after processing (`source_sha256`, `original_unmodified` in `analysis.json`); a mismatch is an `original_modified` error. Downloads are byte-identical to the source. No metadata is embedded in media files; it goes to sidecar JSON files. |
| Portable reports | `analysis.json`, `index.json`, `report.*` and `claude_brief.md` write the home directory as `~`. |

## Video analysis (CPU-optimised)

1. FFmpeg decodes a 320 px, 2 fps stream (`--sample-fps`) into OpenCV.
   Only per-sample numbers are kept in memory.
2. **Hard cut:** 0.5 × HSV-histogram Bhattacharyya distance +
   0.5 × min(1, 4 × mean pixel difference) ≥ `--scene-threshold` (0.35).
3. **Drift segment:** at least `--drift` (3 %) of pixels changed against the
   segment's first sample, and the picture has settled. This catches screen
   recordings, slide builds and forms being filled in.
4. Long segments get an extra frame at least every `--max-gap` s (30).
   If the segments exceed `--max-frames` (60), the weakest cuts are merged
   first (drift cuts before hard cuts).
5. Per segment, the sharpest (Laplacian variance), non-dark sample away from
   the edges is grabbed at full resolution (`ffmpeg -ss T`).
   A repeated picture (dHash plus a tiny-image difference) is marked
   `duplicate_of`, and its OCR is reused.
6. Contact sheets: 4 columns, 20 frames per sheet, labelled `#n mm:ss`.

## OCR

Each image is upscaled to about 1400 px wide, denoised, and read three ways
(grayscale, Otsu, adaptive threshold, with light-on-dark text inverted) with
`--oem 1 --psm 3`. The reading with the best confidence-weighted character
count wins. Words below `--ocr-min-conf` (55) are dropped. Consecutive frames
with ≥ 85 % similar text become one span, which lasts until the end of its
scene.

## Synchronisation

- Scene ↔ speech: transcript segments overlapping the scene.
- Scene ↔ on-screen text: OCR spans overlapping the scene by more than 0.1 s.
- Frame ↔ speech: the words spoken within ±3 s of the frame (`speech_near`).
- `combined.srt/vtt`: speech cues plus `[on screen] …` cues.

## Outputs (per item)

| File | Content |
| --- | --- |
| `analysis.json` | metadata, ffprobe info, hardware, transcript (segments + words), scenes, frames (+OCR, speech_near), OCR spans, timeline, keywords, timings, `claude_analysis` |
| `report.md` / `report.txt` | readable report: metadata, analysis, contact sheets, timeline table, images, transcript, file list |
| `claude_brief.md` | condensed timeline and analysis instructions |
| `transcript.{txt,json,srt,vtt}` | speech |
| `onscreen_text.{txt,md,json,vtt}` | OCR |
| `combined.{srt,vtt}` | speech + on-screen text |
| `frames/`, `contact_sheet_NN.jpg` | representative frames |
| `analysis.md` | Claude's analysis (merged with `attach-analysis`) |

`OUT/index.json` and `OUT/index.md` list all items of a run.

## Limitations

- **Network:** only allowed hosts work (see `NETWORK.md`). YouTube pages,
  player JS and challenge solving (Deno) work here, but YouTube media
  downloads need the `*.googlevideo.com` wildcard, which is not allowed.
  Wikimedia's API rate-limits anonymous clients (HTTP 429).
- **Speed (CPU, 4 threads, Small INT8):** speech runs at about 0.45–0.65 ×
  real time; OCR takes about 1–3 s per frame. A one-hour video takes roughly
  30–40 min for the transcript alone.
- **Accuracy:** the Small model misreads some words, especially synthetic
  speech or names (e.g. "1.250 unidades" heard as "1.150 animales"). Use
  `--model medium` (download needed, slower) for better accuracy.
  The on-screen text helps to cross-check.
- **Language:** detection is per file. In mixed-language audio,
  `--prefer es,en` picks the dominant language; short passages in the
  other language are usually still transcribed in their own language, but
  not always.
- **OCR:** Tesseract suits printed text, UIs and slides. Handwriting,
  stylised fonts, small or low-contrast text, and text on busy video are
  unreliable. Rotated text is not detected (no orientation correction), and
  light text on mid-tone boxes can be missed. Text that appears and
  disappears between sampled frames is missed.
- **Scenes:** fades and camera motion can create extra drift segments,
  which the frame cap merges. Very fast cuts under `--min-scene` (1 s) are
  merged.
- **Analysis:** the summary and insights are written by Claude from the
  extracted data. Nothing is sent to a paid API.
- **Rights:** the tools do not check licences. The user must be authorized
  to download and analyse the content.

## Tests

```bash
cd SKILL && python3 -m pytest tests -v            # 20 tests, about 1-3 min
python3 -m pytest tests -m "not slow"             # skip the end-to-end self-test
python3 scripts/selftest.py [WORKDIR]             # end-to-end only
```

`scripts/selftest.py` generates a 3-slide Spanish/English narrated video and
a text image, serves them on 127.0.0.1, runs the whole pipeline through
yt-dlp and gallery-dl, and checks 30 results. `tests/test_media_intel.py`
covers error classification, the cache, the resume rules, portable paths,
atomic writes, fatal preflight errors, resume after an interrupted run, the
cache across output folders, `--force`, duplicate inputs, error isolation,
the download cache (no network on a second run), library duplicate
detection, bounded retries against a failing server, the blocked-host
report, and that originals stay byte-identical (SHA-256 and mtime).
