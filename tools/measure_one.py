"""Draw one picture and write down the time and memory it took.

    python tools/measure_one.py --device built-in-graphics --width 512 --height 512 --steps 4

Used once at the start to choose the picture size, and by tools/repeat_timings.py later.
Prints one JSON line. Each run is a new process, so the load time is a cold load
(the files may still be in the disk cache of the operating system).
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

PROMPT = "a small red watering can on a wooden table beside a sunny window, warm morning light, soft illustration"


def memory_mb():
    import psutil

    info = psutil.Process().memory_info()
    return round(getattr(info, "peak_wset", info.rss) / 1e6)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--device", default="built-in-graphics")
    p.add_argument("--width", type=int, default=512)
    p.add_argument("--height", type=int, default=512)
    p.add_argument("--steps", type=int, default=4)
    p.add_argument("--repeat", type=int, default=3)
    p.add_argument("--save")
    a = p.parse_args()

    import psutil

    from picture_service.backends import OpenVINOBackend

    psutil.cpu_percent()
    free_before = psutil.virtual_memory().available / 1e6
    start = time.perf_counter()
    backend = OpenVINOBackend(device=a.device)
    backend.load(a.width, a.height)
    load_s = time.perf_counter() - start
    draws, lowest = [], psutil.virtual_memory().available / 1e6
    image = None
    for i in range(a.repeat):
        start = time.perf_counter()
        image = backend.draw(PROMPT, a.width, a.height, a.steps, seed=7 + i, progress=lambda f: None)
        draws.append(round(time.perf_counter() - start, 2))
        lowest = min(lowest, psutil.virtual_memory().available / 1e6)
    if a.save:
        image.save(a.save)
    print(json.dumps({
        "device": backend.device, "width": a.width, "height": a.height, "steps": a.steps,
        "load_s": round(load_s, 1), "draw_s": draws, "peak_process_mb": memory_mb(),
        "free_memory_used_mb": round(free_before - lowest),
        "cpu_load_percent_during": psutil.cpu_percent(), "threads": os.environ.get("OMP_NUM_THREADS"),
        "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }))


if __name__ == "__main__":
    main()
