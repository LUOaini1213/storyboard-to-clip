"""Kill the web server at least 20 times and check the money afterwards.

    python tools/kill_trial.py             about three minutes; finished parts are kept
    python tools/kill_trial.py --fresh     start again

Part 1 freezes the server at each named point and kills it there. Part 2 kills it at random moments.
"""
from __future__ import annotations

import json
import random
import shutil
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools.audit import audit_queue  # noqa: E402
from tools.stack import Stack  # noqa: E402

WORK = ROOT / "work" / "kill_trial"
POINTS = ("before_send", "after_send", "provider_finished", "file_written")
RANDOM_KILLS = 14


def at_points(s):
    """Two rounds over the four points. In each round one picture is interrupted four times."""
    for i, point in enumerate(POINTS * 2):
        if i == len(POINTS):
            s.start_server()  # let the first round finish before the second one begins
            s.until(lambda: s.http.get("/api/projects").json()[0]["state"] == "done", 60, "the first round")
            s.kill_server()
        (s.start_server if i else s.start)(PAUSE_AT=point, MAX_IN_FLIGHT=1)
        if i % len(POINTS) == 0:
            s.make_project(f"round {i} a red kite", cap=16)
        marker = s.folder / "app" / f"paused_at_{point}"
        s.until(marker.exists, 60, point)
        time.sleep(0.3)  # let the service finish the picture while the server is frozen
        s.kill_server()
        marker.unlink()
    s.start_server()


def at_random(s):
    rng = random.Random(11)
    s.start()
    for i in range(8):
        s.make_project(f"random {i} a red kite", cap=16)
    for _ in range(RANDOM_KILLS):
        time.sleep(rng.uniform(0, 0.7))
        s.kill_server()
        s.start_server()


def part(name, action, plan, stand_in_s):
    result = WORK / f"{name}.json"
    if result.exists():
        return json.loads(result.read_text())
    folder = WORK / name
    shutil.rmtree(folder, ignore_errors=True)
    start = time.time()
    with Stack(folder, plan=plan, stand_in_s=stand_in_s) as s:
        action(s)
        s.until(lambda: all(p["state"] == "done" for p in s.http.get("/api/projects").json()), 120, "all projects done")
        r = dict(audit_queue(s), part=name, kills=s.kills, seconds=round(time.time() - start, 1))
    result.write_text(json.dumps(r))
    shutil.rmtree(folder, ignore_errors=True)
    print(r, flush=True)
    return r


def main():
    if "--fresh" in sys.argv:
        shutil.rmtree(WORK, ignore_errors=True)
    WORK.mkdir(parents=True, exist_ok=True)
    faults = {"rules": [{"on": "submit", "kind": "lost_reply", "rate": 0.15, "seed": 8, "delay_s": 0.9},
                        {"on": "submit", "kind": "rate_limit", "rate": 0.15, "seed": 9, "retry_after_s": 0.3}]}
    with ThreadPoolExecutor(2) as pool:
        a = pool.submit(part, "at_named_points", at_points, None, 0.05)
        b = pool.submit(part, "at_random_moments", at_random, faults, 0.25)
        rows = [a.result(), b.result()]
    out = {"what": "The web server process was killed again and again. The picture service kept running. Money is simulated.",
           "kills": sum(r["kills"] for r in rows), "pictures": sum(r["pictures"] for r in rows), "charges": sum(r["charges"] for r in rows),
           "paid_more_than_once": sum(r["paid_more_than_once"] for r in rows), "missing": sum(r["missing"] for r in rows),
           "projects_above_cap": sum(r["projects_above_cap"] for r in rows), "ledger_equals_bill": all(r["ledger_equals_bill"] for r in rows),
           "points": POINTS, "parts": rows}
    (ROOT / "results" / "kill_trial.json").write_text(json.dumps(out, indent=1), encoding="utf8", newline="\n")
    print({k: v for k, v in out.items() if k != "parts"})


if __name__ == "__main__":
    main()
