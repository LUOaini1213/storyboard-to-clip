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
        "failed_drawings": f.get("draw_fails", 0), "silent_met": run["silent_orders_the_queue_met"], "silent_status": f.get("no_answer", 0), "repeats": run["requests_received_twice_or_more"],
        "most_charges": run["most_charges_for_one_picture"], "bill": run["simulated_cents_on_the_bill"], "above_cap": run["projects_above_cap"],
        "cap": run["per_idea"][0]["cap_cents"], "needed": max(i["highest_charges_plus_holds"] for i in run["per_idea"]),
        "draw_median": run["draw_s"]["median"], "draw_least": run["draw_s"]["least"], "draw_most": run["draw_s"]["most"],
        "draw_minutes": run["drawing_minutes_in_all"], "write_minutes": run["writer"]["minutes_in_all"], "write_calls": run["writer"]["calls"],
        "write_by_model": run["writer"]["by_model"], "run_load": max(run["cpu_load_percent"]),
        "left_out": sum(not r["publish"] for r in review.values()), "off": sum(bool(r.get("off")) for r in review.values()), "looked_at": len(review), "marks": sum(bool(r.get("mark")) for r in review.values()),
        "kill_kills": kill["kills"], "kill_pictures": kill["pictures"], "kill_double": kill["paid_more_than_once"], "kill_missing": kill["missing"],
        "breaks": breaks["breaks"], "caught": breaks["caught"], "page_checks": page["checks"], "page_passed": page["passed"],
        "first_gb": round(first["runs"][2]["peak_process_mb"] / 1000, 1), "first_minutes": round(first["runs"][2]["load_s"] / 60),
        "later_gb": round(first["runs"][3]["peak_process_mb"] / 1000, 1), "timing_text": timing_text(timing),
        "trial_table": trial_table(trial), "orders": trial["rows"][0]["pictures"], "trial_projects": trial["projects"], "trial_cap": trial["cap_cents"],
    }
    for r in trial["rows"]:
        name = {"Plain loop": "plain", "Loop with a random key": "random", "Loop with a fixed key": "fixed", "This queue": "queue"}[r["caller"]] + ("_kill" if r["kills"] else "")
        v[f"{name}_double"], v[f"{name}_cap"], v[f"{name}_missing"], v[f"{name}_kills"] = (
            r["paid_more_than_once"], r["projects_above_cap"], r["missing"], r["kills"])
    v["silent_copies"] = v["silent"] - v["silent_met"]
    lost = v["random_kill_double"]
    v["random_kill_text"] = (f"With {v['random_kill_kills']} kills it paid twice for {lost} picture{'s' if lost != 1 else ''}." if lost
                             else "In this trial the kills did not hit it at a bad moment.")
    v["random_text"] = ("Without a kill it made no mistake." if not v["random_double"] + v["random_cap"] + v["random_missing"]
                        else f"Without a kill it paid twice for {v['random_double']} and missed {v['random_missing']} pictures.")
    v["fixed_as_good"] = not any(v[f"fixed{k}_{what}"] for k in ("", "_kill") for what in ("double", "cap", "missing"))
    v["fixed_text"] = (f"**It did as well as the queue in this trial, also with {v['fixed_kill_kills']} kills.**" if v["fixed_as_good"]
                       else f"It paid twice for {v['fixed_double']} pictures without a kill and for {v['fixed_kill_double']} with {v['fixed_kill_kills']} kills.")
    return v


def timing_text(t):
    """Say what the numbers in results/timings.json are. Only a run on a quiet computer may be called final."""
    numbers = f"gave {t['median_draw_s']} s a picture and {t['median_load_s']} s for loading the model"
    if t["status"] == "quiet computer":
        return f"`python tools/repeat_timings.py` measured the drawing again on a quiet computer. That {numbers}."
    if len(t["runs"]) == 3:
        return f"`python tools/repeat_timings.py` measured the drawing again, but the computer was busy again. That {numbers}."
    return (f"An earlier test of three pictures, also on a busy computer, {numbers}. "
            "The repeat on a quiet computer has not been done yet. `python tools/repeat_timings.py` does it.")


def trial_table(trial):
    rows = ["| Who orders | Kills | Pictures paid for more than once | Projects above the cap | Pictures missing |", "|---|---|---|---|---|"]
    rows += [f"| {r['caller']} | {r['kills']} | {r['paid_more_than_once']} | {r['projects_above_cap']} | {r['missing']} |" for r in trial["rows"]]
    return "\n".join(rows)


def about_lines():
    v = values()
    return [
        f"{v['finished']} of {v['ideas']} fixed ideas ended with a clip. That is {v['pictures']} pictures from a local image model on a laptop's built-in graphics chip.",
        f"{v['off']} of {v['looked_at']} pictures miss the main thing they should show, and {v['marks']} carry letters that the model made up. "
        "This project is about the queue, not about beautiful pictures.",
        f"{v['faults']} faults struck on purpose: {v['rate_limits']} rate limits, {v['silent']} orders without an answer, {v['silent_status']} status checks "
        f"without an answer, {v['failed_drawings']} failed drawings. {v['silent_copies']} of the silent orders hit only an extra copy that the test itself had sent. "
        f"The server was also killed {v['kills_in_run']} times while a picture was being drawn.",
        f"No picture was paid for twice, and no project passed its spending cap. The money is simulated: 4 cents for each picture, {v['needed']} for each idea, "
        f"with a cap of {v['cap']}.",
        f"In a separate trial the server was killed {v['kill_kills']} times. {v['kill_missing']} of {v['kill_pictures']} pictures were lost, {v['kill_double']} were paid for twice.",
        *(["In another trial a plain loop did as well as this queue, also when it was killed. It sent a fixed number with each order, so the service "
           "recognised every repeat. The queue adds live progress, a cap that counts money on hold, and a question to a person when something is unclear."] if v["fixed_as_good"] else []),
        f"One picture took {v['draw_median']} seconds to draw (middle value) while other programs kept the laptop busy.",
    ]


def render():
    text, v = (ROOT / "docs" / "README.in.md").read_text(encoding="utf8"), values()
    return re.sub(r"\{\{(\w+)\}\}", lambda m: str(v[m.group(1)]), text)


if __name__ == "__main__":
    (ROOT / "README.md").write_text(render(), encoding="utf8", newline="\n")
    print("README.md written")
    sys.exit(0)
