"""Run the ten fixed ideas through the normal web interface, with practice faults and two kills.

    python tools/run_ideas.py write  --minutes 9     questions and storyboards (language model)
    python tools/run_ideas.py draw   --minutes 9     forty pictures and ten clips (picture model)
    python tools/run_ideas.py report                 writes results/ideas_run.json

Each part can be stopped and started again; the queue in work/ideas/ carries on. Needs the picture
model (tools/fetch_model.py) and Ollama with the language model.
"""
from __future__ import annotations

import argparse
import json
import statistics
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import psutil  # noqa: E402

from app import ledger  # noqa: E402
from tools.stack import Stack  # noqa: E402

WORK = ROOT / "work" / "ideas"
LOG = WORK / "run_log.json"
KILL_AFTER = (10, 27)  # the server is killed after this many finished pictures, while the next one is being drawn
IDEAS = json.loads((ROOT / "data" / "ideas.json").read_text(encoding="utf8"))["ideas"]
END = ("done", "needs_person", "needs_budget", "failed", "stopped")


def load_log():
    return json.loads(LOG.read_text()) if LOG.exists() else {"projects": {}, "kills": [], "sessions": []}


def save_log(log):
    LOG.write_text(json.dumps(log, indent=1))


def make_stack():
    plan = json.loads((ROOT / "data" / "faults_ideas.json").read_text())
    return Stack(WORK, plan=plan, backend="local-image-model", writer="model", settings={"LLM_NUM_GPU": "0"})


def write(s, log, deadline):
    for idea in IDEAS:
        if time.time() > deadline:
            return
        pid = s.post("/api/projects", {"idea": idea["idea"]}, key=f"ideas-{idea['id']}")["id"]
        log["projects"][idea["id"]] = pid
        save_log(log)
        if s.until_state(pid, "questions", "writing", "storyboard", "drawing", *END, seconds=280) == "questions":
            s.post(f"/api/projects/{pid}/answers", {"answers": [idea["details"]]})
        print(idea["id"], s.until_state(pid, "storyboard", "drawing", "joining", *END, seconds=280), flush=True)


def draw(s, log, deadline):
    for idea in IDEAS:
        pid = log["projects"][idea["id"]]
        if s.state(pid) == "storyboard":
            for _ in range(2):  # a double click
                s.post(f"/api/projects/{pid}/draw", key=f"draw-{pid}")
    loads = []
    while time.time() < deadline:
        jobs = s.rows("SELECT state FROM jobs WHERE kind='picture'")
        finished = sum(j["state"] == "done" for j in jobs)
        drawing = s.rows("SELECT id, shot, project_id, progress FROM jobs WHERE state='drawing' AND progress BETWEEN 0.2 AND 0.9")
        if len(log["kills"]) < len(KILL_AFTER) and finished >= KILL_AFTER[len(log["kills"])] and drawing:
            s.kill_server()
            log["kills"].append({"at": time.time(), "finished_before": finished, "being_drawn": drawing[0]})
            save_log(log)
            print("server killed after", finished, "pictures", flush=True)
            time.sleep(3)
            s.start_server()
        states = [s.state(p) for p in log["projects"].values()]
        loads.append(psutil.cpu_percent())
        if all(x in END for x in states):
            break
        time.sleep(0.3)
    log.setdefault("cpu_load", []).append(round(sum(loads) / max(1, len(loads))))
    print(finished, "pictures finished", flush=True)


def clip_check(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)], capture_output=True, text=True)
    return round(float(out.stdout), 1) if out.returncode == 0 else None


def report(s, log):
    bill = s.bill()
    charged = {}
    for c in bill["charges"]:
        charged.setdefault(c["key"].split("-")[0], []).append(c)
    ideas = []
    for idea in IDEAS:
        pid = log["projects"][idea["id"]]
        history = s.history(pid)
        jobs = s.rows("SELECT * FROM jobs WHERE project_id=? AND kind='picture' ORDER BY shot, revision", pid)
        rows = s.rows("SELECT * FROM ledger WHERE project_id=? ORDER BY seq", pid)
        clip = next((e for e in reversed(history) if e["type"] == "clip"), None)
        p = s.rows("SELECT * FROM projects WHERE id=?", pid)[0]
        ordered = next(e["at"] for e in history if e["type"] == "project" and e["state"] == "drawing")
        ideas.append({
            "id": idea["id"], "idea": idea["idea"], "state": p["state"], "writer": p["writer"], "cap_cents": p["cap_cents"],
            "questions": json.loads(p["questions"]),
            "pictures_done": sum(j["state"] == "done" for j in jobs), "failed_tries": sum(j["tries"] for j in jobs),
            "draw_s": [j["draw_s"] for j in jobs], "charges_per_picture": [len(charged.get(j["id"], [])) for j in jobs],
            "highest_charges_plus_holds": ledger.highest_commitment(rows), "clip_s": clip_check(WORK / "app" / "files" / clip["file"]) if clip else None,
            "minutes_from_order_to_clip": round((clip["at"] - ordered) / 60, 1) if clip else None})
    ours = {r["send_key"]: r["cents"] for r in s.rows("SELECT * FROM ledger WHERE kind='charge'")}
    theirs = {c["key"]: c["cents"] for c in bill["charges"]}
    writer = [json.loads(x) for x in (WORK / "app" / "writer_log.jsonl").read_text().splitlines()]
    done = [i for i in ideas if i["state"] == "done" and i["pictures_done"] == 4 and i["clip_s"] and abs(i["clip_s"] - 11.6) < 0.2]
    draws = sorted(d for i in ideas for d in i["draw_s"] if d)
    faults = {}
    for f in bill["faults"]:
        faults[f["kind"]] = faults.get(f["kind"], 0) + 1
    submits = [x for x in bill["submits"]]
    met = len(s.rows("SELECT 1 FROM events WHERE type='job' AND json_extract(data,'$.state')='queued' AND json_extract(data,'$.reason') LIKE 'no answer%'"))
    drawing_minutes = round(sum(x["minutes"] for x in log["sessions"] if x["part"] == "draw"), 1)
    result = {
        "what": "Ten fixed ideas, four pictures each, local image model, practice faults on. Money is simulated.",
        "ideas_finished": len(done), "ideas": len(ideas), "pictures": len(draws), "server_kills": len(log["kills"]),
        "kills": [{"finished_before": k["finished_before"], "progress_of_picture_being_drawn": k["being_drawn"]["progress"]} for k in log["kills"]],
        "faults_that_struck": faults,
        # The service also stays silent on the extra copies that this test sends. The queue never waits for those answers.
        "silent_orders_the_queue_met": met,
        "requests_received_twice_or_more": len(submits) - sum(x["was_new"] for x in submits),
        "most_charges_for_one_picture": max(len(v) for v in charged.values()),
        "simulated_cents_on_the_bill": sum(theirs.values()), "ledger_equals_bill": ours == theirs,
        "projects_above_cap": sum(i["highest_charges_plus_holds"] > i["cap_cents"] for i in ideas),
        "picture": {"width": 640, "height": 384, "steps": 4, "device": "Intel Iris Xe (built-in graphics)"},
        "draw_s": {"median": round(statistics.median(draws), 2), "least": draws[0], "most": draws[-1], "sum_minutes": round(sum(draws) / 60, 1)},
        "drawing_minutes_in_all": drawing_minutes, "under_3_hours": drawing_minutes < 180,
        "cpu_load_percent": log.get("cpu_load"), "timing": "provisional: other heavy programs were running",
        "writer": {"calls": len(writer), "by_model": sum(w["source"] != "template" for w in writer),
                   "asked_again": sum(w["tries"] - 1 for w in writer), "median_s": round(statistics.median(w["seconds"] for w in writer), 1),
                   "minutes_in_all": round(sum(w["seconds"] for w in writer) / 60, 1), "device": "processor only"},
        "per_idea": ideas}
    out = ROOT / "results" / "ideas_run.json"
    out.write_text(json.dumps(result, indent=1, ensure_ascii=False), encoding="utf8", newline="\n")
    print(json.dumps({k: v for k, v in result.items() if k != "per_idea"}, indent=1))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("part", choices=["write", "draw", "report"])
    p.add_argument("--minutes", type=float, default=9)
    a = p.parse_args()
    WORK.mkdir(parents=True, exist_ok=True)
    log, start = load_log(), time.time()
    with make_stack() as s:
        s.start()
        if a.part == "report":
            return report(s, log)
        try:
            {"write": write, "draw": draw}[a.part](s, log, start + 60 * a.minutes)
        finally:
            log["sessions"].append({"part": a.part, "at": start, "minutes": round((time.time() - start) / 60, 2)})
            save_log(log)


if __name__ == "__main__":
    main()
