"""Give the same orders and the same faults to two plain loops and to the queue.

    python tools/fault_trial.py            all six parts, two at a time (about three minutes)
    python tools/fault_trial.py --fresh    forget finished parts and start again

Finished parts are kept in work/fault_trial/, so a stopped trial carries on. The pictures are plain
cards from the stand-in: this trial is about orders and money, not about pictures.
"""
from __future__ import annotations

import json
import shutil
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools.audit import audit_queue, charges_per_picture  # noqa: E402
from tools.stack import Stack  # noqa: E402

WORK = ROOT / "work" / "fault_trial"
PROJECTS, CAP = 15, 16  # a cap of 16 is exactly enough for four pictures of 4 cents
KILL_AT = (15, 30, 45)  # killed the moment the bill shows this many finished pictures
PLAN = {"label": "trial", "rules": [
    {"on": "submit", "kind": "rate_limit", "rate": 0.15, "seed": 1, "retry_after_s": 0.2},
    {"on": "submit", "kind": "lost_reply", "rate": 0.12, "seed": 2, "delay_s": 0.9},
    {"on": "submit", "kind": "lost_request", "rate": 0.05, "seed": 3, "delay_s": 0.9},
    {"on": "draw", "kind": "draw_fails", "rate": 0.08, "seed": 4}]}
CALLERS = {"plain_loop": "Plain loop", "loop_with_key": "Loop with a request key", "queue": "This queue"}


def kill_points(s, kills, alive, restart):
    """Kill the caller right after the service has finished a picture and before the caller can know it."""
    for at in kills:
        while len(s.bill()["charges"]) < at and alive():
            time.sleep(0.005)
        if alive():
            restart()


def loop_part(s, folder, with_key, kills):
    orders = [{"id": i, "cap": CAP, "prompts": [f"trial {i} picture {n}" for n in range(4)]} for i in range(PROJECTS)]
    (folder / "orders.json").write_text(json.dumps(orders))
    out = folder / "files"
    out.mkdir()
    s.start_service()
    start = lambda: s._run("tools.plain_loops", str(folder / "orders.json"), str(s.pictures.base_url), str(out), *(["--key"] if with_key else []))
    process = [start()]

    def restart():
        process[0].kill()
        process[0].wait(10)
        s.kills += 1
        process[0] = start()

    try:
        kill_points(s, kills, lambda: process[0].poll() is None, restart)
        process[0].wait(170)
    finally:
        process[0].kill()
    if not (out / "finished").exists():
        raise RuntimeError(f"the loop did not reach its end, see {folder / 'tools.log'}")
    bill = s.bill()
    per, cents = charges_per_picture(bill), {}
    for prompt, n in per.items():
        cents[prompt.split()[1]] = cents.get(prompt.split()[1], 0) + 4 * n
    faults = {}
    for f in bill["faults"]:
        faults[f["kind"]] = faults.get(f["kind"], 0) + 1
    return {"pictures": 4 * PROJECTS, "charges": len(bill["charges"]), "paid_more_than_once": sum(n > 1 for n in per.values()),
            "missing": 4 * PROJECTS - len(list(out.glob("*.png"))), "projects_above_cap": sum(c > CAP for c in cents.values()), "faults": faults}


def queue_part(s, folder, kills):
    s.start()
    pids = [s.make_project(f"trial {i} a red kite", cap=CAP, draw=False) for i in range(PROJECTS)]
    for pid in pids:
        s.post(f"/api/projects/{pid}/draw")
    done = lambda: all(p["state"] == "done" for p in s.http.get("/api/projects").json())

    def restart():
        s.kill_server()
        s.start_server()

    kill_points(s, kills, lambda: True, restart)
    s.until(done, 170, "all projects done")
    return audit_queue(s)


def part(name):
    caller, _, killed = name.partition("+")
    result = WORK / f"{name}.json"
    if result.exists():
        return
    folder = WORK / name
    shutil.rmtree(folder, ignore_errors=True)
    start = time.time()
    with Stack(folder, plan=PLAN, stand_in_s=0.03) as s:
        kills = KILL_AT if killed else ()
        r = queue_part(s, folder, kills) if caller == "queue" else loop_part(s, folder, caller == "loop_with_key", kills)
        r.update(caller=CALLERS[caller], kills=s.kills, seconds=round(time.time() - start, 1))
    result.write_text(json.dumps(r))
    shutil.rmtree(folder, ignore_errors=True)
    print(name, r, flush=True)


def main():
    if "--fresh" in sys.argv:
        shutil.rmtree(WORK, ignore_errors=True)
    WORK.mkdir(parents=True, exist_ok=True)
    names = [c + k for k in ("", "+kill") for c in CALLERS]
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(part, names))
    rows = [json.loads((WORK / f"{n}.json").read_text()) for n in names]
    out = {"what": "The same 60 orders and the same fault rules for three callers. Counted on the bill of the picture service. Money is simulated.",
           "projects": PROJECTS, "cap_cents": CAP, "price_cents": 4, "fault_plan": PLAN["rules"], "killed_when_the_bill_showed": KILL_AT, "rows": rows}
    (ROOT / "results" / "fault_trial.json").write_text(json.dumps(out, indent=1), encoding="utf8", newline="\n")


if __name__ == "__main__":
    main()
