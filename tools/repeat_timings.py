"""Measure the picture times again, on a quiet computer.

    python tools/repeat_timings.py

Three separate runs, three pictures each, about two minutes in all. Writes results/timings.json with the load
of the processor beside every number. The first run compiles the model if the cache is empty, which takes minutes.
"""
from __future__ import annotations

import json
import statistics
import subprocess
import sys
import time
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parents[1]


def main():
    runs = []
    for i in range(3):
        before = psutil.cpu_percent(2)
        done = subprocess.run([sys.executable, str(ROOT / "tools" / "measure_one.py"), "--width", "640", "--height", "384"],
                              capture_output=True, text=True, cwd=ROOT)
        if done.returncode:
            raise SystemExit(done.stderr[-800:])
        runs.append({"cpu_load_percent_before": before, **json.loads(done.stdout.strip().splitlines()[-1])})
        print(runs[-1], flush=True)
    draws = sorted(d for r in runs for d in r["draw_s"])
    quiet = all(r["cpu_load_percent_before"] < 25 for r in runs)
    out = {"what": "One picture of 640 x 384 pixels in 4 steps on the built-in graphics chip", "median_draw_s": statistics.median(draws),
           "least_draw_s": draws[0], "most_draw_s": draws[-1], "median_load_s": statistics.median(r["load_s"] for r in runs),
           "most_process_mb": max(r["peak_process_mb"] for r in runs),
           "status": "quiet computer" if quiet else "provisional: other programs were running", "at": time.strftime("%Y-%m-%d %H:%M"), "runs": runs}
    (ROOT / "results" / "timings.json").write_text(json.dumps(out, indent=1), encoding="utf8", newline="\n")
    print({k: v for k, v in out.items() if k != "runs"})


if __name__ == "__main__":
    main()
