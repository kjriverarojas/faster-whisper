"""Hardware detection: CPU threads (cgroup aware), RAM, CUDA GPUs."""

import os
import shutil
import subprocess
from pathlib import Path


def cpu_threads():
    try:
        n = len(os.sched_getaffinity(0))
    except AttributeError:
        n = os.cpu_count() or 1
    try:
        quota, period = Path("/sys/fs/cgroup/cpu.max").read_text().split()
        if quota != "max":
            n = min(n, max(1, int(int(quota) / int(period))))
    except (OSError, ValueError):
        pass
    return n


def ram_bytes():
    total = avail = None
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal:"):
                total = int(line.split()[1]) * 1024
            elif line.startswith("MemAvailable:"):
                avail = int(line.split()[1]) * 1024
    except OSError:
        pass
    try:
        lim = Path("/sys/fs/cgroup/memory.max").read_text().strip()
        if lim != "max" and total:
            total = min(total, int(lim))
    except (OSError, ValueError):
        pass
    return total, avail


def detect():
    info = {"cpu_threads": cpu_threads(), "cpu_model": None, "gpus": []}
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                info["cpu_model"] = line.split(":", 1)[1].strip()
                break
    except OSError:
        pass
    info["ram_total_bytes"], info["ram_available_bytes"] = ram_bytes()
    n_gpu = 0
    try:
        import ctranslate2
        n_gpu = ctranslate2.get_cuda_device_count()
    except Exception:
        pass
    if n_gpu and shutil.which("nvidia-smi"):
        try:
            out = subprocess.run(
                ["nvidia-smi", "--query-gpu=name,memory.total",
                 "--format=csv,noheader"],
                capture_output=True, text=True, timeout=10).stdout
            info["gpus"] = [l.strip() for l in out.splitlines() if l.strip()]
        except Exception:
            info["gpus"] = ["cuda"] * n_gpu
    elif n_gpu:
        info["gpus"] = ["cuda"] * n_gpu
    if n_gpu:
        info["device"], info["compute_type"] = "cuda", "float16"
    else:
        info["device"], info["compute_type"] = "cpu", "int8"
    return info


def describe(hw):
    gb = lambda b: f"{b / 2**30:.1f} GiB" if b else "?"
    return (f"CPU: {hw['cpu_model']} ({hw['cpu_threads']} threads) | "
            f"RAM: {gb(hw['ram_total_bytes'])} total, "
            f"{gb(hw['ram_available_bytes'])} free | "
            f"GPU: {', '.join(hw['gpus']) or 'none'} | "
            f"whisper: {hw['device']}/{hw['compute_type']}")
