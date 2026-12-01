"""Acquire inputs: download URLs with yt-dlp or gallery-dl, classify files.

Downloads land in a library organised by source and date:

    <library>/yt-dlp/<Extractor>/<YYYY-MM-DD>/<title> [<id>].<ext>   (+ .info.json)
    <library>/gallery-dl/<category>/<YYYY-MM-DD>/<file>             (+ .json)

The date is the publication date when the site gives one, otherwise the
download date. Originals are kept as downloaded (no re-encoding); sidecar JSON
keeps the site's metadata.
"""

import json
from datetime import date
import os
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlparse

SKILL_DIR = Path(__file__).resolve().parents[2]
GALLERY_DL_CONFIG = SKILL_DIR / "config" / "gallery-dl.json"
DEFAULT_LIBRARY = Path(os.environ.get("MI_LIBRARY", "~/media-library")).expanduser()

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tif",
             ".tiff", ".avif", ".heic"}
AUDIO_EXT = {".mp3", ".m4a", ".aac", ".wav", ".flac", ".ogg", ".oga",
             ".opus", ".wma", ".aiff", ".aif"}
VIDEO_EXT = {".mp4", ".mkv", ".webm", ".mov", ".avi", ".m4v", ".ogv",
             ".flv", ".wmv", ".ts", ".mpg", ".mpeg", ".3gp"}
SIDECAR = (".json", ".part", ".ytdl", ".description", ".txt")


def log(msg):
    print(msg, file=sys.stderr, flush=True)


def is_url(s):
    return urlparse(s).scheme in ("http", "https")


# --------------------------------------------------------------------------
def probe(path):
    """Return (kind, info) where kind is video | audio | image | unknown."""
    path = Path(path)
    ext = path.suffix.lower()
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-print_format", "json",
             "-show_format", "-show_streams", str(path)],
            capture_output=True, text=True, timeout=60)
        info = json.loads(out.stdout or "{}")
    except Exception:
        info = {}
    streams = info.get("streams", [])
    fmt = info.get("format", {})
    vids = [s for s in streams if s.get("codec_type") == "video"
            and not s.get("disposition", {}).get("attached_pic")]
    auds = [s for s in streams if s.get("codec_type") == "audio"]
    still_codecs = {"mjpeg", "png", "webp", "bmp", "tiff", "gif", "av1"}
    if ext in IMAGE_EXT:
        kind = "image"
    elif vids and fmt.get("format_name", "").startswith("image2"):
        kind = "image"
    elif vids and (vids[0].get("codec_name") not in still_codecs
                   or float(fmt.get("duration") or 0) > 0.5):
        kind = "video"
    elif auds:
        kind = "audio"
    elif ext in VIDEO_EXT:
        kind = "video"
    elif ext in AUDIO_EXT:
        kind = "audio"
    else:
        kind = "unknown"
    summary = {
        "duration": float(fmt["duration"]) if fmt.get("duration") else None,
        "format": fmt.get("format_name"),
        "size_bytes": int(fmt["size"]) if fmt.get("size") else path.stat().st_size,
        "bit_rate": int(fmt["bit_rate"]) if fmt.get("bit_rate") else None,
        "tags": fmt.get("tags", {}),
        "video": [{k: s.get(k) for k in ("codec_name", "width", "height",
                                          "avg_frame_rate", "pix_fmt")}
                  for s in vids],
        "audio": [{k: s.get(k) for k in ("codec_name", "sample_rate",
                                          "channels")} for s in auds],
    }
    return kind, summary


# --------------------------------------------------------------------------
def _ytdlp(url, library, cookies=None, playlist=False):
    import yt_dlp

    base = library / "yt-dlp"
    opts = {
        # best quality: separate best video + best audio, merged without
        # re-encoding by FFmpeg; fall back to the best single file.
        "format": "bv*+ba/b",
        "outtmpl": str(base / "%(extractor_key)s"
                       / ("%(upload_date>%Y-%m-%d|"
                          + date.today().isoformat() + ")s")
                       / "%(title).100B [%(id)s].%(ext)s"),
        "writeinfojson": True,
        "writethumbnail": True,
        "writesubtitles": True,
        "subtitleslangs": ["es.*", "en.*"],
        "noplaylist": not playlist,
        "quiet": True,
        "noprogress": True,
        # no FFmpegMetadata: single-file downloads stay byte-identical to
        # the original; all metadata is kept in the .info.json sidecar
        "windowsfilenames": True,
    }
    if cookies:
        opts["cookiefile"] = cookies
    files = []
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
        entries = info.get("entries") or [info]
        for e in entries:
            if not e:
                continue
            for d in e.get("requested_downloads") or []:
                p = d.get("filepath") or d.get("_filename")
                if p and Path(p).exists():
                    files.append((Path(p), _ytdlp_meta(e)))
    return files


def _ytdlp_meta(e):
    keep = ("id", "title", "description", "uploader", "uploader_id",
            "channel", "upload_date", "timestamp", "duration", "webpage_url",
            "extractor_key", "license", "tags", "categories", "view_count",
            "like_count", "width", "height", "fps", "vcodec", "acodec",
            "format", "chapters")
    return {"downloader": "yt-dlp", **{k: e.get(k) for k in keep if e.get(k) is not None}}


def _gallerydl(url, library, cookies=None):
    exe = shutil.which("gallery-dl") or [sys.executable, "-m", "gallery_dl"]
    cmd = ([exe] if isinstance(exe, str) else exe) + [
        "--config", str(GALLERY_DL_CONFIG), "-d", str(library / "gallery-dl")]
    if cookies:
        cmd += ["--cookies", cookies]
    cmd.append(url)
    res = subprocess.run(cmd, capture_output=True, text=True)
    files = []
    for line in res.stdout.splitlines():
        line = line.strip()
        p = Path(line[2:] if line.startswith("# ") else line)  # "# " = already had it
        if p.suffix and p.exists() and not line.endswith(SIDECAR):
            meta = {"downloader": "gallery-dl"}
            side = Path(str(p) + ".json")
            if side.exists():
                try:
                    meta.update(json.loads(side.read_text()))
                except ValueError:
                    pass
            files.append((_redate(p, meta), meta))
    if not files:
        raise RuntimeError("gallery-dl: " + (res.stderr.strip().splitlines() or
                                             ["no files"])[-1])
    return files


def _meta_date(meta):
    """YYYY-MM-DD from gallery-dl metadata ('date' or 'timestamp')."""
    d = meta.get("date")
    if isinstance(d, str) and len(d) >= 10 and d[4] == "-" and d[7] == "-":
        return d[:10]
    ts = meta.get("timestamp")
    if isinstance(ts, (int, float)):
        from datetime import datetime, timezone
        return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d")
    if isinstance(ts, str) and len(ts) >= 10 and ts[4] == "-":
        return ts[:10]
    return None


def _redate(path, meta):
    """Some extractors only know a file's date after gallery-dl picked the
    folder; move the file (and its .json) into <category>/<real date>/."""
    real = _meta_date(meta)
    folder = path.parent
    if not real or folder.name == real or len(folder.name) != 10:
        return path
    dst_dir = folder.parent / real
    dst_dir.mkdir(parents=True, exist_ok=True)
    dst = dst_dir / path.name
    if dst.exists():
        path.unlink()
    else:
        path.rename(dst)
    side = Path(str(path) + ".json")
    if side.exists():
        side.replace(Path(str(dst) + ".json"))
    try:
        folder.rmdir()
    except OSError:
        pass
    return dst


def _gallerydl_has_extractor(url):
    try:
        from gallery_dl import extractor
        ex = extractor.find(url)
    except Exception:
        return None
    if ex is None:
        return None
    return ex.category


def download(url, library=DEFAULT_LIBRARY, cookies=None, prefer=None,
             playlist=False):
    """Download one URL. Returns [(path, metadata)].

    gallery-dl first when it has a site-specific extractor (image hosts,
    galleries, social sites) or for a direct image link; yt-dlp first
    otherwise (video/audio sites, direct media links). Each falls back to
    the other.
    """
    library = Path(library).expanduser()
    library.mkdir(parents=True, exist_ok=True)
    cat = _gallerydl_has_extractor(url)
    ext = Path(urlparse(url).path).suffix.lower()
    if prefer:
        order = [prefer, "yt-dlp" if prefer == "gallery-dl" else "gallery-dl"]
    elif ext in IMAGE_EXT or (cat and cat not in ("directlink", "ytdl", "generic")):
        order = ["gallery-dl", "yt-dlp"]
    else:
        order = ["yt-dlp", "gallery-dl"]
    errors = []
    for tool in order:
        try:
            log(f"[download] {tool}: {url}")
            files = (_gallerydl(url, library, cookies) if tool == "gallery-dl"
                     else _ytdlp(url, library, cookies, playlist))
            if files:
                for _, m in files:
                    m.setdefault("source_url", url)
                return files
        except Exception as e:  # noqa: BLE001 - try the other tool
            errors.append(f"{tool}: {str(e).strip()[:300]}")
    raise RuntimeError("download failed; " + " | ".join(errors))


def collect(inputs, library=DEFAULT_LIBRARY, cookies=None, prefer=None,
            playlist=False):
    """Turn URLs / files / folders into a list of media items."""
    items = []
    for inp in inputs:
        if is_url(inp):
            for path, meta in download(inp, library, cookies, prefer, playlist):
                items.append({"path": path, "source": meta})
            continue
        p = Path(inp).expanduser()
        if p.is_dir():
            for f in sorted(p.rglob("*")):
                if f.is_file() and f.suffix.lower() in IMAGE_EXT | AUDIO_EXT | VIDEO_EXT:
                    items.append({"path": f, "source": {"local_path": str(f.resolve())}})
        elif p.is_file():
            items.append({"path": p, "source": {"local_path": str(p.resolve())}})
        else:
            raise FileNotFoundError(inp)
    for it in items:
        it["kind"], it["probe"] = probe(it["path"])
    return items
