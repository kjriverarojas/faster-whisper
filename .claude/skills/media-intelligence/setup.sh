#!/bin/bash
# Media toolchain: yt-dlp, gallery-dl, FFmpeg, faster-whisper (Small), OpenCV,
# Tesseract spa+eng, media-transcribe and the media-intelligence skill.
# Idempotent; keeps tools that are already installed. Run as root.
set -e
export DEBIAN_FRONTEND=noninteractive
BR=claude/eager-noether-934evb
REPO=https://github.com/kjriverarojas/faster-whisper
SK=.claude/skills/media-intelligence

# 1. System packages (only when something is missing)
TD=$(ls -d /usr/share/tesseract-ocr/*/tessdata 2>/dev/null | head -1)
if ! command -v ffmpeg >/dev/null || ! command -v tesseract >/dev/null \
   || [ ! -f "$TD/spa.traineddata" ] || [ ! -f "$TD/eng.traineddata" ] \
   || ! command -v espeak-ng >/dev/null; then
  apt-get update -qq || true
  apt-get install -y -qq ffmpeg tesseract-ocr tesseract-ocr-eng tesseract-ocr-spa \
    espeak-ng >/dev/null || echo "WARN: apt install failed"
fi

# 2. Python packages (PyAV < 19: faster-whisper 1.2.1 breaks on PyAV 19)
pip install -q -U faster-whisper "yt-dlp[default]" gallery-dl \
  opencv-python-headless pytesseract "av>=11,<19"

# 3. Whisper Small model (needs the Hugging Face hosts in the network policy)
python3 -c "from huggingface_hub import snapshot_download as d; d('Systran/faster-whisper-small')" \
  || echo "WARN: Small model not downloaded (Hugging Face hosts allowed?)"

# 4. Skill + scripts: this folder, else the checkout, else clone the branch
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)
if [ -f "$HERE/SKILL.md" ]; then SRC=$HERE; FW=$(cd "$HERE/../../.." && pwd)
elif [ -f "faster-whisper/$SK/SKILL.md" ]; then FW=faster-whisper; SRC=$FW/$SK
else
  rm -rf /opt/fw-tools
  if git clone -q --depth 1 -b "$BR" "$REPO" /opt/fw-tools; then FW=/opt/fw-tools; SRC=$FW/$SK
  else echo "WARN: could not fetch the media-intelligence skill"; exit 0; fi
fi
if [ -f "$FW/tools/media_transcribe.py" ]; then
  install -m 755 "$FW/tools/media_transcribe.py" /usr/local/bin/media-transcribe
fi
DEST=$HOME/.claude/skills/media-intelligence
if [ "$(cd "$SRC" && pwd)" != "$DEST" ]; then
  mkdir -p "$HOME/.claude/skills" && rm -rf "$DEST" && cp -r "$SRC" "$DEST"
fi
mkdir -p "$HOME/.config/gallery-dl"
[ -f "$HOME/.config/gallery-dl/config.json" ] \
  || cp "$DEST/config/gallery-dl.json" "$HOME/.config/gallery-dl/config.json"
printf '#!/bin/sh\nexec python3 %s/scripts/media_intel.py "$@"\n' "$DEST" > /usr/local/bin/media-intel
chmod 755 /usr/local/bin/media-intel
echo "media toolchain ready: media-intel doctor"
