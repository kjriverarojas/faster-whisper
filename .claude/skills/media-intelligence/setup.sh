#!/bin/bash
# Media toolchain: yt-dlp (+Deno, yt-dlp-ejs), gallery-dl, FFmpeg, faster-whisper
# (Small), OpenCV, Tesseract spa+eng, media-transcribe and the media-intelligence
# skill. Idempotent and pinned (requirements.lock); never removes installed tools.
# MI_UPGRADE=1 installs the latest versions instead of the pinned ones.
# Never aborts: every step reports its own failure as WARN, so a fresh
# session always starts.
export DEBIAN_FRONTEND=noninteractive
REPO=https://github.com/kjriverarojas/faster-whisper
SK=.claude/skills/media-intelligence
MODEL_REV=536b0662742c02347bc0e980a01041f333bce120
DENO_VER=2.9.6
# Exact skill commit to install. The environment's copy of this script sets it,
# so each skill update changes the script (and refreshes cached containers).
SKILL_REV=${SKILL_REV:-}

# 1. Skill source: this folder; else SKILL_REV; else the checkout; else clone
#    (branch, then master)
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)
FW=/opt/fw-tools
if [ -f "$HERE/SKILL.md" ]; then SRC=$HERE; FW=$(cd "$HERE/../../.." && pwd)
elif [ -n "$SKILL_REV" ] && rm -rf "$FW" && git init -q "$FW" \
     && git -C "$FW" fetch -q --depth 1 "$REPO" "$SKILL_REV" \
     && git -C "$FW" checkout -q FETCH_HEAD && [ -f "$FW/$SK/SKILL.md" ]; then SRC=$FW/$SK
elif [ -f "faster-whisper/$SK/SKILL.md" ]; then FW=$(cd faster-whisper && pwd); SRC=$FW/$SK
else
  [ -n "$SKILL_REV" ] && echo "WARN: could not fetch skill commit $SKILL_REV"
  rm -rf "$FW"
  for BR in claude/eager-noether-934evb master; do
    git clone -q --depth 1 -b "$BR" "$REPO" "$FW" 2>/dev/null && [ -f "$FW/$SK/SKILL.md" ] && break
    rm -rf "$FW"
  done
  [ -d "$FW" ] && SRC=$FW/$SK || { echo "WARN: media-intelligence skill not found"; SRC=; }
fi

# 2. System packages (only when something is missing)
TD=$(ls -d /usr/share/tesseract-ocr/*/tessdata 2>/dev/null | head -1)
if ! command -v ffmpeg >/dev/null || ! command -v tesseract >/dev/null \
   || [ ! -f "$TD/spa.traineddata" ] || [ ! -f "$TD/eng.traineddata" ] \
   || ! command -v espeak-ng >/dev/null; then
  apt-get update -qq || true
  apt-get install -y -qq ffmpeg tesseract-ocr tesseract-ocr-eng tesseract-ocr-spa \
    espeak-ng >/dev/null || echo "WARN: apt install failed"
fi

# 3. Python packages (pinned; already-satisfied pins are left alone)
if [ "${MI_UPGRADE:-0}" != 1 ] && [ -f "$SRC/requirements.lock" ]; then
  pip install -q -r "$SRC/requirements.lock" || echo "WARN: pinned pip install failed"
else
  pip install -q -U faster-whisper "yt-dlp[default]" gallery-dl opencv-python-headless \
    pytesseract "av>=11,<19" pytest || echo "WARN: pip install failed"
fi

# 4. Deno for yt-dlp's YouTube challenges (official npm package by denoland)
if ! deno --version 2>/dev/null | grep -q "deno $DENO_VER"; then
  if command -v npm >/dev/null; then npm install -g --silent "deno@$DENO_VER" \
    || echo "WARN: deno install failed"
  else echo "WARN: npm not found; install Deno to use YouTube"; fi
fi

# 5. Whisper Small model, pinned revision. Needs huggingface.co plus the CDN it
#    redirects to (us.aws.cdn.hf.co or us.gcp.cdn.hf.co). Up to 3 tries,
#    alternating Xet and plain HTTP downloads.
GET_MODEL="from huggingface_hub import snapshot_download as d; d('Systran/faster-whisper-small', revision='$MODEL_REV')"
MODEL_OK=
for XET in 0 1 0; do
  HF_HUB_DISABLE_XET=$XET python3 -c "$GET_MODEL" >/dev/null 2>&1 && { MODEL_OK=1; break; }
  sleep 5
done
[ -n "$MODEL_OK" ] || echo "WARN: Small model not downloaded (Hugging Face hosts allowed?)"

# 6. Commands, skill, gallery-dl config (an existing user config is kept)
[ -f "$FW/tools/media_transcribe.py" ] && install -m 755 "$FW/tools/media_transcribe.py" /usr/local/bin/media-transcribe
if [ -n "$SRC" ]; then
  DEST=$HOME/.claude/skills/media-intelligence
  if [ "$(cd "$SRC" && pwd)" != "$DEST" ]; then
    mkdir -p "$HOME/.claude/skills" && rm -rf "$DEST.new" && cp -r "$SRC" "$DEST.new" \
      && rm -rf "$DEST" && mv "$DEST.new" "$DEST"
  fi
  mkdir -p "$HOME/.config/gallery-dl"
  [ -f "$HOME/.config/gallery-dl/config.json" ] \
    || cp "$DEST/config/gallery-dl.json" "$HOME/.config/gallery-dl/config.json"
  printf '#!/bin/sh\nexec python3 %s/scripts/media_intel.py "$@"\n' "$DEST" > /usr/local/bin/media-intel
  chmod 755 /usr/local/bin/media-intel
  media-intel doctor >/dev/null 2>&1 && echo "media toolchain ready (media-intel doctor: OK)" \
    || echo "WARN: media-intel doctor reports problems; run it for details"
fi
exit 0
