"""Video frames, scene changes, representative frames and contact sheets.

CPU strategy: FFmpeg (multithreaded) decodes a small, low frame-rate stream
(default 2 fps, 320 px wide) piped as raw BGR into OpenCV. Scene analysis
runs on those small frames only, keeping just a few numbers per sample in
memory. Full-resolution stills are then pulled with fast input seeking
(`ffmpeg -ss T -i ...`) for the chosen timestamps only.
"""

import json
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np

from .hardware import cpu_threads


def log(msg):
    print(msg, file=sys.stderr, flush=True)


def _ts(t):
    t = max(0.0, float(t))
    h, rem = divmod(int(t), 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def video_info(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
         "stream=width,height,avg_frame_rate,nb_frames:format=duration",
         "-print_format", "json", str(path)],
        capture_output=True, text=True, check=True).stdout
    d = json.loads(out)
    st = (d.get("streams") or [{}])[0]
    num, _, den = (st.get("avg_frame_rate") or "0/1").partition("/")
    fps = float(num) / float(den or 1) if float(den or 1) else 0.0
    return {"width": st.get("width"), "height": st.get("height"),
            "fps": round(fps, 3),
            "duration": float(d.get("format", {}).get("duration") or 0)}


def _sample_stream(path, sample_fps, width):
    """Yield (t, small_bgr_frame) from an FFmpeg pipe."""
    info = video_info(path)
    w = width
    h = int(round(info["height"] * w / info["width"] / 2) * 2) if info["width"] else w
    cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
           "-i", str(path), "-an", "-sn",
           "-vf", f"fps={sample_fps},scale={w}:{h}:flags=area",
           "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE)
    size = w * h * 3
    i = 0
    try:
        while True:
            buf = proc.stdout.read(size)
            if len(buf) < size:
                break
            yield i / sample_fps, np.frombuffer(buf, np.uint8).reshape(h, w, 3)
            i += 1
    finally:
        proc.stdout.close()
        proc.wait()


def _hist(frame):
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    h = cv2.calcHist([hsv], [0, 1, 2], None, [16, 4, 4],
                     [0, 180, 0, 256, 0, 256])
    return cv2.normalize(h, h).flatten()


def dhash(img, size=8):
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    g = cv2.resize(g, (size + 1, size), interpolation=cv2.INTER_AREA)
    bits = (g[:, 1:] > g[:, :-1]).flatten()
    return int("".join("1" if b else "0" for b in bits), 2)


def hamming(a, b):
    return bin(a ^ b).count("1")


def detect_scenes(path, sample_fps=2.0, threshold=0.35, min_scene=1.0,
                  width=320, drift=0.03):
    """Return (scenes, samples).

    Hard cut: the combined score of HSV-histogram distance and pixel
    difference to the previous sample exceeds `threshold`.
    Drift cut (screen recordings, slides building up, forms being filled):
    at least `drift` of the pixels differ clearly from the scene's first
    sample and the picture has settled (almost no change from the previous
    sample). Drift cuts get a low score, so they are merged first when the
    frame budget is tight. drift=0 disables them."""
    cv2.setNumThreads(cpu_threads())
    samples = []          # (t, sharpness, brightness, score)
    cuts = []             # (t, score, kind)
    prev_hist = prev_gray = anchor = None
    for t, frame in _sample_stream(path, sample_fps, width):
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        hist = _hist(frame)
        if prev_hist is None:
            score, d_pix = 0.0, 1.0
            cuts.append((t, 1.0, "start"))
            anchor = gray
        else:
            d_hist = cv2.compareHist(prev_hist, hist, cv2.HISTCMP_BHATTACHARYYA)
            d_pix = float(np.mean(cv2.absdiff(gray, prev_gray))) / 255.0
            score = 0.5 * d_hist + 0.5 * min(1.0, d_pix * 4)
            since = t - cuts[-1][0]
            if score >= threshold and since >= min_scene:
                cuts.append((t, score, "cut"))
                anchor = gray
            elif drift and d_pix < 0.01 and since >= 2 * min_scene:
                changed = float(np.mean(cv2.absdiff(gray, anchor) > 25))
                if changed >= drift:
                    cuts.append((t, min(0.2, changed), "drift"))
                    anchor = gray
        sharp = float(cv2.Laplacian(gray, cv2.CV_64F).var())
        samples.append((t, sharp, float(gray.mean()), score))
        prev_hist, prev_gray = hist, gray
    if not samples:
        return [], []
    end_t = samples[-1][0] + 1.0 / sample_fps
    scenes = []
    for i, (start, score, kind) in enumerate(cuts):
        end = cuts[i + 1][0] if i + 1 < len(cuts) else end_t
        scenes.append({"start": round(start, 3), "end": round(end, 3),
                       "cut_score": round(score, 4), "cut": kind})
    return scenes, samples


def _merge_weakest(scenes, max_scenes):
    scenes = [dict(s) for s in scenes]
    while len(scenes) > max(1, max_scenes):
        i = min(range(1, len(scenes)), key=lambda k: scenes[k]["cut_score"])
        scenes[i - 1]["end"] = scenes[i]["end"]
        del scenes[i]
    return scenes


def _pick_times(scene, samples, max_gap):
    """Best (sharp, not dark) sample per window of at most `max_gap` s."""
    start, end = scene["start"], scene["end"]
    n = max(1, int(np.ceil((end - start) / max_gap)))
    step = (end - start) / n
    picks = []
    for k in range(n):
        a, b = start + k * step, start + (k + 1) * step
        margin = (b - a) * 0.15            # avoid transitions at the edges
        cand = [s for s in samples if a + margin <= s[0] < b - margin] or \
               [s for s in samples if a <= s[0] < b]
        if not cand:
            picks.append(((a + b) / 2, 0.0, 0.0))
            continue
        lit = [s for s in cand if s[2] > 20] or cand
        best = max(lit, key=lambda s: s[1])
        picks.append((best[0], best[1], best[2]))
    return picks


def grab_frame(path, t, dst, quality=2):
    subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
                    "-y", "-ss", f"{t:.3f}", "-i", str(path), "-frames:v", "1",
                    "-q:v", str(quality), str(dst)], check=True)
    return Path(dst)


def extract_frames(path, out_dir, every=None, fps=None, quality=2):
    """Plain frame extraction: one JPEG every `every` seconds (or at `fps`)."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    rate = fps if fps else 1.0 / float(every or 1.0)
    subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
                    "-y", "-i", str(path), "-vf", f"fps={rate}",
                    "-q:v", str(quality), str(out_dir / "frame_%06d.jpg")],
                   check=True)
    files = sorted(out_dir.glob("frame_*.jpg"))
    return [{"index": i, "time": round(i / rate, 3), "path": str(f)}
            for i, f in enumerate(files)]


def contact_sheets(frames, out_base, cols=4, thumb_w=360, per_sheet=20,
                   title=""):
    """Grid of thumbnails labelled '#n  mm:ss'. Returns list of paths."""
    sheets = []
    frames = [f for f in frames if f.get("path")]
    for si in range(0, len(frames), per_sheet):
        chunk = frames[si:si + per_sheet]
        thumbs = []
        for f in chunk:
            img = cv2.imread(f["path"])
            if img is None:
                continue
            h = int(img.shape[0] * thumb_w / img.shape[1])
            img = cv2.resize(img, (thumb_w, h), interpolation=cv2.INTER_AREA)
            label = f"#{f['index']}"
            if f.get("time") is not None:
                label += f"  {_ts(f['time'])}"
            cv2.rectangle(img, (0, 0), (thumb_w, 26), (0, 0, 0), -1)
            cv2.putText(img, label, (6, 19), cv2.FONT_HERSHEY_SIMPLEX, 0.6,
                        (255, 255, 255), 1, cv2.LINE_AA)
            thumbs.append(img)
        if not thumbs:
            continue
        th = max(t.shape[0] for t in thumbs)
        rows = (len(thumbs) + cols - 1) // cols
        pad, head = 6, 34 if title else 0
        sheet = np.full((head + rows * (th + pad) + pad,
                         cols * (thumb_w + pad) + pad, 3), 30, np.uint8)
        if title:
            cv2.putText(sheet, title[:110], (pad, 24), cv2.FONT_HERSHEY_SIMPLEX,
                        0.65, (230, 230, 230), 1, cv2.LINE_AA)
        for k, t in enumerate(thumbs):
            r, c = divmod(k, cols)
            y, x = head + pad + r * (th + pad), pad + c * (thumb_w + pad)
            sheet[y:y + t.shape[0], x:x + thumb_w] = t
        dst = Path(f"{out_base}_{len(sheets) + 1:02d}.jpg")
        cv2.imwrite(str(dst), sheet, [cv2.IMWRITE_JPEG_QUALITY, 85])
        sheets.append(str(dst))
    return sheets


def analyze_video(path, out_dir, sample_fps=2.0, threshold=0.35,
                  min_scene=1.0, max_gap=30.0, max_frames=60, title="",
                  drift=0.03):
    """Scenes + representative full-resolution frames + contact sheets."""
    out_dir = Path(out_dir)
    frames_dir = out_dir / "frames"
    frames_dir.mkdir(parents=True, exist_ok=True)
    info = video_info(path)
    scenes, samples = detect_scenes(path, sample_fps, threshold, min_scene,
                                    drift=drift)
    detected = len(scenes)
    # each scene yields >= 1 frame; merge the weakest cuts to respect the cap
    scenes = _merge_weakest(scenes, max_frames)
    frames, tinies = [], {}
    for si, sc in enumerate(scenes):
        sc["index"] = si
        sc["duration"] = round(sc["end"] - sc["start"], 3)
        sc["frames"] = []
        for t, sharp, bright in _pick_times(sc, samples, max_gap):
            if len(frames) >= max_frames:
                break
            idx = len(frames)
            dst = frames_dir / f"frame_{idx:03d}_{t:09.3f}s.jpg".replace(".", "_", 1)
            grab_frame(path, t, dst)
            img = cv2.imread(str(dst))
            fr = {"index": idx, "scene": si, "time": round(t, 3),
                  "timecode": _ts(t), "path": str(dst),
                  "sharpness": round(sharp, 1), "brightness": round(bright, 1)}
            if img is not None:
                fr["dhash"] = f"{dhash(img):016x}"
                tiny = cv2.resize(img, (64, 36), interpolation=cv2.INTER_AREA)
                # same picture shown again (e.g. a slide): near-identical
                # colours and structure, not just a similar layout
                for prev in frames:
                    pt = tinies.get(prev["index"])
                    if pt is not None and hamming(int(prev["dhash"], 16), dhash(img)) <= 6 \
                            and float(np.mean(cv2.absdiff(pt, tiny))) < 4.0:
                        fr["duplicate_of"] = prev.get("duplicate_of", prev["index"])
                        break
                tinies[idx] = tiny
            frames.append(fr)
            sc["frames"].append(idx)
    sheets = contact_sheets(frames, out_dir / "contact_sheet", title=title)
    log(f"[vision] {detected} scene(s) detected, {len(scenes)} kept, "
        f"{len(frames)} representative frame(s), {len(sheets)} contact sheet(s)")
    return {"video": info, "sample_fps": sample_fps,
            "scene_threshold": threshold, "scenes_detected": detected,
            "scenes": scenes, "frames": frames, "contact_sheets": sheets}
