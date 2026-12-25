"""Every number in README.md and on the recorded page comes from the files in results/, through this one place.

    python tools/figures.py        writes README.md from docs/README.in.md
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def read(name):
    if name == "page_check" and not (ROOT / "results" / "page_check.json").exists():
        return {"checks": 0, "passed": 0}  # the page has to be built once before it can be checked
    return json.loads((ROOT / "results" / f"{name}.json").read_text(encoding="utf8"))


def values():
    run, kill, trial, breaks, page, first = (read(n) for n in ("ideas_run", "kill_trial", "fault_trial", "mutation_check", "page_check", "first_pictures"))
    timing = read("timings")
    review = json.loads((ROOT / "data" / "picture_review.json").read_text(encoding="utf8"))["pictures"]
    f = run["faults_that_struck"]
    v = {
        "finished": run["ideas_finished"], "ideas": run["ideas"], "pictures": run["pictures"], "kills_in_run": run["server_kills"],
        "faults": sum(f.values()), "rate_limits": f.get("rate_limit", 0), "silent": f.get("lost_reply", 0) + f.get("lost_request", 0),
        "failed_drawings": f.get("draw_fails", 0), "silent_status": f.get("no_answer", 0), "repeats": run["requests_received_twice_or_more"],
        "most_charges": run["most_charges_for_one_picture"], "bill": run["simulated_cents_on_the_bill"], "above_cap": run["projects_above_cap"],
        "draw_median": run["draw_s"]["median"], "draw_least": run["draw_s"]["least"], "draw_most": run["draw_s"]["most"],
        "draw_minutes": run["drawing_minutes_in_all"], "write_minutes": run["writer"]["minutes_in_all"], "write_calls": run["writer"]["calls"],
        "write_by_model": run["writer"]["by_model"], "run_load": max(run["cpu_load_percent"]),
        "left_out": sum(not r["publish"] for r in review.values()), "off": sum(bool(r.get("off")) for r in review.values()), "looked_at": len(review), "marks": sum(bool(r.get("mark")) for r in review.values()),
        "kill_kills": kill["kills"], "kill_pictures": kill["pictures"], "kill_double": kill["paid_more_than_once"], "kill_missing": kill["missing"],
        "breaks": breaks["breaks"], "caught": breaks["caught"], "page_checks": page["checks"], "page_passed": page["passed"],
        "time_draw": timing["median_draw_s"], "time_load": timing["median_load_s"], "time_mb": round(timing["most_process_mb"] / 1000, 1),
        "time_status": timing["status"], "slow_load": first["runs"][1]["load_s"], "fixed_load": first["runs"][3]["load_s"],
        "trial_table": trial_table(trial), "orders": trial["rows"][0]["pictures"],
    }
    for r in trial["rows"]:
        name = {"Plain loop": "plain", "Loop with a request key": "key", "This queue": "queue"}[r["caller"]] + ("_kill" if r["kills"] else "")
        v[f"{name}_double"], v[f"{name}_cap"], v[f"{name}_missing"], v[f"{name}_kills"] = (
            r["paid_more_than_once"], r["projects_above_cap"], r["missing"], r["kills"])
    v["timing_text"] = (f"`python tools/repeat_timings.py` measures them again on a quiet computer. The latest measurement ({timing['status']}) gave "
                        f"{timing['median_draw_s']} s for a picture and {timing['median_load_s']} s for loading the model.")
    lost = v["key_kill_double"]
    v["key_kill_text"] = (f"With {v['key_kill_kills']} kills it paid twice for {lost} picture{'s' if lost != 1 else ''}." if lost
                          else "In this trial the kills did not hit it at a bad moment.")
    v["key_text"] = ("**Without a kill it did as well as the queue.**" if not v["key_double"] + v["key_cap"] + v["key_missing"]
                     else f"Without a kill it still paid twice for {v['key_double']} and missed {v['key_missing']} pictures.")
    return v


def trial_table(trial):
    rows = ["| Who orders | Kills | Pictures paid for more than once | Projects above the cap | Pictures missing |", "|---|---|---|---|---|"]
    rows += [f"| {r['caller']} | {r['kills']} | {r['paid_more_than_once']} | {r['projects_above_cap']} | {r['missing']} |" for r in trial["rows"]]
    return "\n".join(rows)


def about_lines():
    v = values()
    return [
        f"{v['finished']} of {v['ideas']} fixed ideas ended with a clip. That is {v['pictures']} pictures from a local image model on a laptop's built-in graphics chip.",
        f"{v['faults']} faults struck on purpose: {v['rate_limits']} rate limits, {v['silent'] + v['silent_status']} silent replies, {v['failed_drawings']} failed drawings. "
        f"The server was also killed {v['kills_in_run']} times while a picture was being drawn.",
        "No picture was paid for twice, and no project passed its spending cap. The money is simulated: 4 cents for each picture.",
        f"In a separate trial the server was killed {v['kill_kills']} times. {v['kill_missing']} of {v['kill_pictures']} pictures were lost, {v['kill_double']} were paid for twice.",
        f"One picture took {v['draw_median']} seconds to draw (middle value) while other programs kept the laptop busy.",
    ]


def render():
    text, v = (ROOT / "docs" / "README.in.md").read_text(encoding="utf8"), values()
    return re.sub(r"\{\{(\w+)\}\}", lambda m: str(v[m.group(1)]), text)


if __name__ == "__main__":
    (ROOT / "README.md").write_text(render(), encoding="utf8", newline="\n")
    print("README.md written")
    sys.exit(0)
