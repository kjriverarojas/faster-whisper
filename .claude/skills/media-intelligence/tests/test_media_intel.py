"""Regression tests for media-intelligence (run: python3 -m pytest tests -v).

Builds small media with FFmpeg (+ espeak-ng when available), runs the real
CLI in subprocesses with an isolated cache (MI_CACHE) and library, and checks
resume, caching, duplicates, structured errors, retry limits, download cache
and that originals are never modified.
"""

import functools
import glob
import hashlib
import http.server
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

SKILL = Path(__file__).resolve().parents[1]
CLI = SKILL / "scripts" / "media_intel.py"
sys.path.insert(0, str(SKILL / "scripts"))

from mi import state  # noqa: E402

FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def run_cli(*args, env=None, timeout=600):
    res = subprocess.run([sys.executable, str(CLI), *map(str, args)],
                         capture_output=True, text=True, env=env, timeout=timeout)
    return res


def load_index(out):
    return json.loads((Path(out) / "index.json").read_text())


def ok_items(index):
    return [i for i in index if i["status"] == "ok"]


# ------------------------------------------------------------- fixtures ---
@pytest.fixture(scope="session")
def media(tmp_path_factory):
    d = tmp_path_factory.mktemp("media")
    wav = d / "speech.wav"
    if shutil.which("espeak-ng"):
        subprocess.run(["espeak-ng", "-v", "es", "-s", "150", "-w", str(wav),
                        "Hola. Esta es una prueba corta del sistema."], check=True)
    else:
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                        "sine=frequency=440:duration=4", str(wav)], check=True)
    for i, (color, text) in enumerate([("navy", "Primera escena"), ("darkgreen", "Second scene")]):
        tf = d / f"t{i}.txt"
        tf.write_text(text)
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                        f"color=c={color}:s=640x360:r=25:d=2.5", "-vf",
                        f"drawtext=fontfile={FONT}:textfile={tf}:fontsize=40:"
                        f"fontcolor=white:x=(w-tw)/2:y=(h-th)/2",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(d / f"p{i}.mp4")],
                       check=True)
    (d / "list.txt").write_text("file 'p0.mp4'\nfile 'p1.mp4'\n")
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0",
                    "-i", str(d / "list.txt"), "-i", str(wav), "-map", "0:v", "-map", "1:a",
                    "-c:v", "copy", "-c:a", "aac", "-shortest", str(d / "clip.mp4")],
                   check=True)
    tf = d / "img.txt"
    tf.write_text("Factura 2026 total 450")
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    "color=c=white:s=800x200", "-frames:v", "1", "-vf",
                    f"drawtext=fontfile={FONT}:textfile={tf}:fontsize=44:fontcolor=black:"
                    "x=40:y=70", str(d / "note.png")], check=True)
    return {"video": d / "clip.mp4", "image": d / "note.png", "dir": d}


@pytest.fixture()
def env(tmp_path):
    e = dict(os.environ, MI_CACHE=str(tmp_path / "cache"))
    return e


class _Counting(http.server.SimpleHTTPRequestHandler):
    hits = []
    status = None

    def log_message(self, *a):
        pass

    def do_GET(self):
        type(self).hits.append(self.path)
        if type(self).status:
            self.send_error(type(self).status)
            return
        super().do_GET()

    do_HEAD = do_GET


@pytest.fixture()
def server(media):
    handler_cls = type("H", (_Counting,), {"hits": [], "status": None})
    srv = http.server.ThreadingHTTPServer(
        ("127.0.0.1", 0), functools.partial(handler_cls, directory=str(media["dir"])))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}", handler_cls
    srv.shutdown()


# ---------------------------------------------------------- unit tests ---
@pytest.mark.parametrize("msg,code", [
    ("Tunnel connection failed: 403 Forbidden (agent proxy: no rule or network "
     "setting allows this host) for url: https://cdn.example.org/x", "network_blocked"),
    ("HTTP Error 429: Too Many Requests", "rate_limited"),
    ("Sign in to confirm you're not a bot", "auth_required"),
    ("Unsupported URL: https://foo.invalid/", "unsupported"),
    ("HTTP Error 404: Not Found", "not_found"),
    ("Read timed out.", "timeout"),
    ("something odd", "internal_error"),
])
def test_classify_codes(msg, code):
    e = state.classify(RuntimeError(msg), "download", "u")
    assert e.code == code
    d = e.to_dict()
    assert d["stage"] == "download" and d["input"] == "u" and d["hint"]
    if code == "network_blocked":
        assert d["details"]["host"] == "cdn.example.org"


def test_cache_roundtrip(tmp_path):
    c = state.Cache(tmp_path)
    assert c.get("t", "k1") is None
    c.put("t", "k1", {"a": 1})
    assert c.get("t", "k1") == {"a": 1} and (c.hits, c.misses) == (1, 1)
    off = state.Cache(tmp_path, enabled=False)
    assert off.get("t", "k1") is None


def test_item_state_resume_rules(tmp_path):
    s = state.ItemState(tmp_path, "abc")
    f = tmp_path / "x.json"
    f.write_text("{}")
    s.mark("transcript", {"model": "small"})
    s2 = state.ItemState(tmp_path, "abc")
    assert s2.done("transcript", {"model": "small"}, [f])
    assert not s2.done("transcript", {"model": "medium"}, [f])      # params changed
    assert not s2.done("transcript", {"model": "small"}, [tmp_path / "gone"])
    assert not state.ItemState(tmp_path, "other").done("transcript", {"model": "small"})


def test_portable_hides_home():
    home = str(Path.home())
    assert state.portable({"p": [f"{home}/media-library/a.mp4"]}) == \
        {"p": ["~/media-library/a.mp4"]}


def test_model_cached_without_refs(tmp_path, monkeypatch):
    """setup.sh downloads a pinned commit: no refs/main, snapshot only."""
    from huggingface_hub import constants
    snap = (tmp_path / "models--Systran--faster-whisper-small" / "snapshots" / "abc123")
    snap.mkdir(parents=True)
    monkeypatch.setattr(constants, "HF_HUB_CACHE", str(tmp_path))
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    assert state.model_cached("small") is None            # no model.bin yet
    (snap / "model.bin").write_bytes(b"x")
    assert state.model_cached("small") == str(snap)


def test_atomic_write_json(tmp_path):
    p = state.write_json(tmp_path / "a" / "b.json", {"x": 1})
    assert json.loads(p.read_text()) == {"x": 1}
    assert not list((tmp_path / "a").glob("*.tmp"))


# ---------------------------------------------------- pipeline tests ---
def test_preflight_missing_language_is_fatal(media, tmp_path, env):
    out = tmp_path / "out"
    r = run_cli("run", media["image"], "-o", out, "--ocr-langs", "spa+zzz", env=env)
    assert r.returncode == 3
    errs = json.loads((out / "errors.json").read_text())
    assert any(e["code"] == "dependency_missing" and "zzz" in e["message"] for e in errs)


def test_run_resume_cache_force_and_originals(media, tmp_path, env):
    video = media["video"]
    before_sha, before_mtime = sha(video), video.stat().st_mtime_ns
    out = tmp_path / "out"

    r1 = run_cli("run", video, "-o", out, env=env)
    assert r1.returncode == 0, r1.stderr[-2000:]
    item = ok_items(load_index(out))[0]
    assert item["original_unmodified"] is True
    assert item["resumed_stages"] == [] and item["cache_hits"] == []
    item_dir = Path(item["out_dir"]).expanduser()
    a = json.loads((item_dir / "analysis.json").read_text())
    assert a["source_sha256"] == before_sha
    assert len(a["vision"]["scenes"]) == 2
    ocr_text = " ".join(s["text"] for s in a["ocr_spans"]).lower()
    assert "primera" in ocr_text and "second" in ocr_text

    # resume: everything is reused, nothing recomputed
    t0 = time.time()
    r2 = run_cli("run", video, "-o", out, env=env)
    assert r2.returncode == 0
    item2 = ok_items(load_index(out))[0]
    assert set(item2["resumed_stages"]) == {"transcript", "vision", "ocr"}
    assert "model small loaded" not in r2.stderr          # Whisper never loaded
    assert time.time() - t0 < 30

    # interrupted run: the OCR stage output is lost → only OCR is redone
    (item_dir / "stages" / "ocr.json").unlink()
    r3 = run_cli("run", video, "-o", out, env=env)
    item3 = ok_items(load_index(out))[0]
    assert set(item3["resumed_stages"]) == {"transcript", "vision"}

    # new output folder, same cache → transcript and OCR come from the cache
    out2 = tmp_path / "out2"
    r4 = run_cli("run", video, "-o", out2, env=env)
    item4 = ok_items(load_index(out2))[0]
    assert "transcript" in item4["cache_hits"]
    a4 = json.loads((Path(item4["out_dir"]).expanduser() / "analysis.json").read_text())
    assert all(f["ocr"].get("cached") for f in a4["vision"]["frames"])
    assert "model small loaded" not in r4.stderr

    # --force recomputes every stage
    r5 = run_cli("run", video, "-o", out, "--force", "--no-cache", env=env)
    assert ok_items(load_index(out))[0]["resumed_stages"] == []
    assert "model small loaded" in r5.stderr

    # the original was never touched
    assert sha(video) == before_sha and video.stat().st_mtime_ns == before_mtime
    for r in (r3, r4, r5):
        assert r.returncode == 0


def test_duplicates_processed_once(media, tmp_path, env):
    copy = tmp_path / "same_content.png"
    shutil.copy(media["image"], copy)
    out = tmp_path / "out"
    r = run_cli("run", media["image"], copy, media["image"], "-o", out, env=env)
    assert r.returncode == 0, r.stderr[-1500:]
    idx = load_index(out)
    assert [i["status"] for i in idx].count("ok") == 1
    assert [i["status"] for i in idx].count("duplicate") == 2
    a = json.loads((Path(ok_items(idx)[0]["out_dir"]).expanduser() /
                    "analysis.json").read_text())
    assert "factura" in a["images"][0]["ocr"]["text"].lower()


def test_errors_are_isolated_and_structured(media, tmp_path, env):
    out = tmp_path / "out"
    r = run_cli("run", tmp_path / "missing.mp4", media["image"], "-o", out, env=env)
    assert r.returncode == 2
    idx = load_index(out)
    assert len(ok_items(idx)) == 1
    bad = [i for i in idx if i["status"] == "error"]
    assert bad and bad[0]["error"]["code"] == "not_found"
    assert json.loads((out / "errors.json").read_text())[0]["stage"] == "input"


def test_download_cache_hash_index_and_unmodified(media, tmp_path, env, server):
    base, handler = server
    lib = tmp_path / "lib"
    r1 = run_cli("download", f"{base}/clip.mp4", "--library", lib, env=env)
    assert r1.returncode == 0, r1.stderr[-1500:]
    path = Path(r1.stdout.strip().splitlines()[0].split("\t")[0])
    assert sha(path) == sha(media["video"])                # byte-identical
    assert "/yt-dlp/Generic/" in str(path)
    n = len(handler.hits)
    r2 = run_cli("download", f"{base}/clip.mp4", "--library", lib, env=env)
    assert r2.returncode == 0 and "cached" in r2.stderr
    assert len(handler.hits) == n                          # no network at all
    # a changed library copy is not trusted: the URL is fetched again
    path.write_bytes(b"corrupted")
    r2b = run_cli("download", f"{base}/clip.mp4", "--library", lib, env=env)
    assert r2b.returncode == 0 and "fetching again" in r2b.stderr
    assert len(handler.hits) > n
    assert sha(path) == sha(media["video"])                # fresh, correct copy
    assert list(path.parent.glob(glob.escape(path.name) + ".changed-*"))  # kept aside
    # same bytes under another URL → reported as a duplicate in the library
    shutil.copy(media["video"], media["dir"] / "clip_copy.mp4")
    r3 = run_cli("download", f"{base}/clip_copy.mp4", "--library", lib, env=env)
    assert "duplicate_of=" in r3.stdout


def test_retry_limit_bounds_failures(tmp_path, env, server):
    base, handler = server
    handler.status = 503
    t0 = time.time()
    r = run_cli("download", f"{base}/nothing.mp4", "--library", tmp_path / "lib",
                "--retries", "1", "--timeout", "5", env=env, timeout=180)
    elapsed = time.time() - t0
    assert r.returncode == 2
    err = json.loads(r.stderr.split("[error] ", 1)[1].splitlines()[0])
    assert err["stage"] == "download" and err["details"]["attempts"]
    assert len(handler.hits) <= 12 and elapsed < 120


def test_blocked_host_reported_with_host(tmp_path, env):
    r = run_cli("download", "https://example.com/video.mp4", "--library", tmp_path / "lib",
                "--retries", "0", "--timeout", "10", env=env, timeout=180)
    assert r.returncode == 2
    err = json.loads(r.stderr.split("[error] ", 1)[1].splitlines()[0])
    # inside the cloud sandbox the proxy blocks example.com; elsewhere it is a 404
    assert err["code"] in ("network_blocked", "not_found")
    if err["code"] == "network_blocked":
        assert err["details"]["host"] == "example.com"


@pytest.mark.slow
def test_selftest_end_to_end(tmp_path):
    r = subprocess.run([sys.executable, str(SKILL / "scripts" / "selftest.py"),
                        str(tmp_path / "st")], capture_output=True, text=True,
                       timeout=900)
    assert r.returncode == 0, r.stdout[-3000:]
    assert "30/30 passed" in r.stdout or "/30 passed" in r.stdout
