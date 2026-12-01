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

from .state import (MIError, classify, file_fingerprint, read_json, sha256_file,
                    write_json)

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
def _ytdlp(url, library, cookies=None, playlist=False, retries=3, timeout=30):
    import yt_dlp

    base = library / "yt-dlp"
    backoff = {"http": lambda n: min(2 ** n, 30), "fragment": lambda n: min(2 ** n, 30),
               "extractor": lambda n: min(2 ** n, 30)}
    opts = {
        # bounded retries with exponential back-off (max 30 s per wait)
        "retries": retries, "fragment_retries": retries,
        "extractor_retries": retries, "file_access_retries": 2,
        "retry_sleep_functions": backoff, "socket_timeout": timeout,
        # resumable: keep .part files and continue them; never overwrite
        "continuedl": True, "nopart": False, "overwrites": False,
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


def _gallerydl(url, library, cookies=None, retries=3, timeout=30,
               process_timeout=1800):
    exe = shutil.which("gallery-dl") or [sys.executable, "-m", "gallery_dl"]
    cmd = ([exe] if isinstance(exe, str) else exe) + [
        "--config", str(GALLERY_DL_CONFIG), "-d", str(library / "gallery-dl"),
        "-o", f"extractor.retries={retries}", "-o", f"downloader.retries={retries}",
        "-o", f"extractor.timeout={timeout}", "-o", f"downloader.timeout={timeout}"]
    if cookies:
        cmd += ["--cookies", cookies]
    cmd.append(url)
    try:
        res = subprocess.run(cmd, capture_output=True, text=True,
                             timeout=process_timeout)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"gallery-dl: timed out after {process_timeout}s")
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
        errs = [l for l in res.stderr.strip().splitlines() if "error" in l.lower()]
        raise RuntimeError("gallery-dl: " + " | ".join(
            (errs or res.stderr.strip().splitlines() or ["no files"])[-3:]))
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


URL_INDEX = ".mi-url-index.json"     # url -> files already downloaded
HASH_INDEX = ".mi-hash-index.json"   # sha256 -> first path with that content


def _index(library, name):
    return read_json(Path(library) / name, {}) or {}


def register(library, url, files):
    """Record downloaded files in the library indexes. Returns
    [(path, meta, duplicate_of_or_None)]."""
    library = Path(library)
    urls, hashes = _index(library, URL_INDEX), _index(library, HASH_INDEX)
    out = []
    for p, meta in files:
        digest = sha256_file(p)
        meta["sha256"] = digest
        first = hashes.get(digest)
        dup = first if first and first != str(p) and Path(first).exists() else None
        if not dup:
            hashes[digest] = str(p)
        else:
            meta["duplicate_of"] = dup
        out.append((p, meta, dup))
    if url:
        urls[url] = [{"path": str(p), "sha256": m["sha256"],
                      "meta": {k: v for k, v in m.items() if k != "description"}}
                     for p, m, _ in out]
        write_json(library / URL_INDEX, urls)
    write_json(library / HASH_INDEX, hashes)
    return out


def cached_download(url, library):
    """Files from an earlier download of the same URL, if all still exist
    with the same content (SHA-256 re-checked; no network access needed).
    A missing or changed file means the URL is downloaded again."""
    entries = _index(library, URL_INDEX).get(url)
    if not entries:
        return None
    out = []
    for e in entries:
        p = Path(e["path"])
        if not p.exists():
            log(f"[download] library copy missing, fetching again: {p}")
            return None
        digest = sha256_file(p)
        if digest != e["sha256"]:
            # keep whatever is there (never destroy data), then re-download
            aside = p.with_name(f"{p.name}.changed-{digest[:8]}")
            p.rename(aside)
            log(f"[download] library copy changed; moved to {aside.name}, fetching again")
            return None
        out.append((p, dict(e["meta"], sha256=e["sha256"], cached=True)))
    return out


def download(url, library=DEFAULT_LIBRARY, cookies=None, prefer=None,
             playlist=False, retries=3, timeout=30, refresh=False):
    """Download one URL. Returns [(path, metadata)].

    A URL downloaded before is served from the library (no network) unless
    refresh=True. gallery-dl goes first when it has a site-specific
    extractor (image hosts, galleries, social sites) or for a direct image
    link; yt-dlp first otherwise. Each falls back to the other. Raises
    MIError with a classified code when both fail.
    """
    library = Path(library).expanduser()
    library.mkdir(parents=True, exist_ok=True)
    if not refresh:
        hit = cached_download(url, library)
        if hit:
            log(f"[download] cached: {url}")
            return hit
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
            files = (_gallerydl(url, library, cookies, retries, timeout)
                     if tool == "gallery-dl"
                     else _ytdlp(url, library, cookies, playlist, retries, timeout))
            if files:
                for _, m in files:
                    m.setdefault("source_url", url)
                return [(p, m) for p, m, _ in register(library, url, files)]
        except Exception as e:  # noqa: BLE001 - try the other tool
            errors.append(classify(e, "download", url))
    # report the most specific cause (a blocked host beats "unsupported")
    rank = ["network_blocked", "auth_required", "rate_limited", "geo_or_drm",
            "not_found", "timeout", "network_error", "unsupported", "internal_error"]
    best = min(errors, key=lambda e: rank.index(e.code) if e.code in rank else 99)
    best.details = dict(best.details, attempts=[
        {"tool": t, "code": e.code, "message": e.message[:300]}
        for t, e in zip(order, errors)])
    raise best


def collect(inputs, library=DEFAULT_LIBRARY, cookies=None, prefer=None,
            playlist=False, retries=3, timeout=30, refresh=False):
    """Turn URLs / files / folders into media items.

    Returns (items, errors). A failing input does not stop the others.
    Items with identical content (SHA-256) are flagged 'duplicate_of'.
    """
    items, errors = [], []
    for inp in inputs:
        try:
            if is_url(inp):
                for path, meta in download(inp, library, cookies, prefer, playlist,
                                           retries, timeout, refresh):
                    items.append({"path": Path(path), "source": meta, "input": inp})
                continue
            p = Path(inp).expanduser()
            if p.is_dir():
                for f in sorted(p.rglob("*")):
                    if f.is_file() and f.suffix.lower() in IMAGE_EXT | AUDIO_EXT | VIDEO_EXT:
                        items.append({"path": f, "input": inp,
                                      "source": {"local_path": str(f.resolve())}})
            elif p.is_file():
                items.append({"path": p, "input": inp,
                              "source": {"local_path": str(p.resolve())}})
            else:
                raise MIError("input", "not_found", f"no such file or folder: {inp}",
                              "Check the path.", input=inp)
        except Exception as e:  # noqa: BLE001
            errors.append(classify(e, "download" if is_url(inp) else "input", inp))
    seen = {}
    for it in items:
        it["sha256"] = it["source"].get("sha256") or sha256_file(it["path"])
        it["fingerprint"] = file_fingerprint(it["path"])
        if it["sha256"] in seen:
            it["duplicate_of"] = seen[it["sha256"]]
        else:
            seen[it["sha256"]] = str(it["path"])
            it["kind"], it["probe"] = probe(it["path"])
    return items, errors
