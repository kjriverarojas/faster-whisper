"""Hashing, caching, resumable stage state, structured errors, preflight.

Cache  : ~/.cache/media-intelligence (override with MI_CACHE). Transcripts are
         cached by (media SHA-256, model, language options); OCR results by
         (frame image SHA-256, languages, confidence). Delete the folder to
         clear it.
State  : <item out dir>/state.json records the input hash and, per stage,
         the parameters it ran with. A re-run skips stages whose inputs and
         parameters are unchanged and whose files still exist (resume).
Errors : MIError carries stage / code / message / hint / retriable. Known
         failures (blocked host, HTTP 429, login wall, unsupported URL,
         missing dependency, ...) are classified so callers can act on them.
"""

import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

STATE_VERSION = 2
CACHE_DIR = Path(os.environ.get("MI_CACHE", "~/.cache/media-intelligence")).expanduser()
HOME = str(Path.home())


def log(msg):
    print(msg, file=sys.stderr, flush=True)


# ---------------------------------------------------------------- hashing --
def sha256_file(path, chunk=1 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as f:          # read-only: originals are never written
        for block in iter(lambda: f.read(chunk), b""):
            h.update(block)
    return h.hexdigest()


def params_key(params):
    blob = json.dumps(params, sort_keys=True, default=str).encode()
    return hashlib.sha256(blob).hexdigest()[:16]


def file_fingerprint(path):
    st = Path(path).stat()
    return {"size": st.st_size, "mtime_ns": st.st_mtime_ns}


# ------------------------------------------------------------ atomic I/O --
def portable(obj):
    """Replace the home directory with '~' in every string (no user paths
    in shared reports)."""
    if isinstance(obj, str):
        return obj.replace(HOME, "~") if HOME not in ("", "/") else obj
    if isinstance(obj, dict):
        return {k: portable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [portable(v) for v in obj]
    return obj


def write_json(path, data, make_portable=False):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if make_portable:
        data = portable(data)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2, default=str)
    os.replace(tmp, path)
    return path


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


# ------------------------------------------------------------------ cache --
class Cache:
    def __init__(self, root=CACHE_DIR, enabled=True):
        self.root = Path(root)
        self.enabled = enabled
        self.hits = self.misses = 0

    def _path(self, kind, key):
        return self.root / kind / key[:2] / f"{key}.json"

    def get(self, kind, key):
        if not self.enabled:
            return None
        data = read_json(self._path(kind, key))
        if data is None:
            self.misses += 1
        else:
            self.hits += 1
        return data

    def put(self, kind, key, value):
        if self.enabled:
            write_json(self._path(kind, key), value)
        return value


# ------------------------------------------------------------ stage state --
class ItemState:
    """Per-item resumable state (out_dir/state.json)."""

    def __init__(self, out_dir, input_sha256):
        self.path = Path(out_dir) / "state.json"
        data = read_json(self.path, {}) or {}
        if data.get("version") != STATE_VERSION or data.get("input_sha256") != input_sha256:
            data = {"version": STATE_VERSION, "input_sha256": input_sha256, "stages": {}}
        self.data = data

    def done(self, stage, params, files=()):
        st = self.data["stages"].get(stage)
        return bool(st and st.get("params") == params and st.get("status") == "done"
                    and all(Path(f).exists() for f in files))

    def mark(self, stage, params, status="done", **extra):
        self.data["stages"][stage] = {"params": params, "status": status, **extra}
        write_json(self.path, self.data)

    def complete(self):
        return self.data.get("complete", False)

    def set_complete(self, value=True):
        self.data["complete"] = value
        write_json(self.path, self.data)


# ----------------------------------------------------------------- errors --
class MIError(Exception):
    def __init__(self, stage, code, message, hint=None, retriable=False,
                 input=None, details=None):
        super().__init__(message)
        self.stage, self.code, self.message = stage, code, message
        self.hint, self.retriable = hint, retriable
        self.input, self.details = input, details or {}

    def to_dict(self):
        return {k: v for k, v in {
            "stage": self.stage, "code": self.code, "message": self.message,
            "hint": self.hint, "retriable": self.retriable, "input": self.input,
            **({"details": self.details} if self.details else {})}.items()
            if v is not None}


_RULES = [
    # (code, regex, hint, retriable)
    ("network_blocked",
     r"no rule or network setting allows this host|CONNECT tunnel failed, response 403"
     r"|Tunnel connection failed: 403",
     "The environment's network policy blocks {host}. Ask the user before "
     "allowing it (see docs/NETWORK.md).", False),
    ("rate_limited", r"\b429\b|Too Many Requests|too many requests",
     "The site rate-limited this client. Wait and retry later; do not work "
     "around the limit.", True),
    ("auth_required",
     r"login required|log in|sign in to confirm|cookies|private video|"
     r"requested content is not available|account",
     "The site requires a login or the content is private. Only use "
     "--cookies for the user's own account.", False),
    ("geo_or_drm", r"geo.?restrict|not available in your country|DRM",
     "Geo-restricted or DRM-protected: not supported.", False),
    ("not_found", r"\b404\b|not found|does not exist|Unable to open file|No such file",
     "Check the URL or path.", False),
    ("unsupported", r"Unsupported URL|No suitable extractor|no files",
     "No downloader supports this URL.", False),
    ("timeout", r"timed out|Read timed out|TimeoutError|timeout",
     "Network timeout; retry later.", True),
    ("network_error", r"Connection refused|Connection reset|Name or service not known"
     r"|Temporary failure in name resolution|Unable to connect",
     "Network error; check connectivity.", True),
]


def _blocked_host(text, input=None):
    """Host that was blocked: an explicit 'for url:' first, then the input
    URL, then any other URL in the message except tool bug-report links."""
    from urllib.parse import urlparse
    m = re.search(r"for url: https?://([^/\s:'\"]+)", text)
    if m:
        return m.group(1)
    if input and urlparse(str(input)).scheme in ("http", "https"):
        return urlparse(str(input)).hostname
    for host in re.findall(r"https?://([^/\s:'\"]+)", text):
        if host not in ("github.com", "yt-dlp.org"):
            return host
    return None


def classify(exc, stage, input=None):
    """Turn any exception into an MIError with a stable code."""
    if isinstance(exc, MIError):
        if input and not exc.input:
            exc.input = input
        return exc
    text = f"{exc.__class__.__name__}: {exc}"
    for code, rx, hint, retriable in _RULES:
        if re.search(rx, text, re.I):
            host = _blocked_host(text, input) or "the site"
            return MIError(stage, code, str(exc)[:600], hint.format(host=host),
                           retriable, input,
                           {"host": host} if code == "network_blocked" else None)
    return MIError(stage, "internal_error", text[:600],
                   "Unexpected error; see the message.", False, input)


# -------------------------------------------------------------- preflight --
def model_cached(model="small"):
    """Path of a locally cached faster-whisper model, or None.

    A download pinned to a commit (setup.sh) creates no refs/main, so a plain
    local_files_only lookup misses it; fall back to any complete snapshot."""
    if Path(model).exists():
        return str(model)
    repo = model if "/" in model else f"Systran/faster-whisper-{model}"
    try:
        from huggingface_hub import snapshot_download
        return snapshot_download(repo, local_files_only=True)
    except Exception:  # noqa: BLE001
        pass
    try:
        from huggingface_hub import constants
        base = Path(constants.HF_HUB_CACHE) / ("models--" + repo.replace("/", "--"))
        snaps = sorted((base / "snapshots").glob("*/model.bin"))
        return str(snaps[-1].parent) if snaps else None
    except Exception:  # noqa: BLE001
        return None


def preflight(need_asr=True, need_vision=True, need_ocr=True, need_download=False,
              model="small", ocr_langs="spa+eng"):
    """Fast dependency check (no model loading). Returns list of MIError."""
    errs = []

    def miss(what, hint):
        errs.append(MIError("preflight", "dependency_missing", f"{what} is missing",
                            hint + " — run setup.sh"))

    for exe in ("ffmpeg", "ffprobe"):
        if not shutil.which(exe):
            miss(exe, "apt-get install ffmpeg")
    mods = []
    if need_asr:
        mods += [("faster_whisper", "pip install faster-whisper"),
                 ("ctranslate2", "pip install ctranslate2")]
    if need_vision or need_ocr:
        mods.append(("cv2", "pip install opencv-python-headless"))
    if need_ocr:
        mods.append(("pytesseract", "pip install pytesseract"))
    if need_download:
        mods += [("yt_dlp", "pip install 'yt-dlp[default]'"),
                 ("gallery_dl", "pip install gallery-dl")]
    import importlib.util
    for mod, hint in mods:
        if importlib.util.find_spec(mod) is None:
            miss(f"python module {mod}", hint)
    if need_asr and importlib.util.find_spec("faster_whisper"):
        if not model_cached(model):
            errs.append(MIError(
                "preflight", "model_missing",
                f"Whisper model '{model}' is not in the local cache",
                "It will be downloaded on first use if huggingface.co, "
                "us.aws.cdn.hf.co and us.gcp.cdn.hf.co are allowed; "
                "otherwise run setup.sh.", retriable=True))
    if need_ocr:
        if not shutil.which("tesseract"):
            miss("tesseract", "apt-get install tesseract-ocr")
        elif importlib.util.find_spec("pytesseract"):
            import pytesseract
            try:
                have = set(pytesseract.get_languages(config=""))
            except Exception:
                have = set()
            for lang in ocr_langs.split("+"):
                if lang not in have:
                    miss(f"tesseract language '{lang}'",
                         f"apt-get install tesseract-ocr-{lang}")
    return errs
