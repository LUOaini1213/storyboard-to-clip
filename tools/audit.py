"""Compare what was ordered, what arrived, and what the picture service charged for."""
from __future__ import annotations

import json
from collections import Counter

from app import ledger


def charges_per_picture(bill):
    """Every picture in a trial has its own description, so equal descriptions mean the same picture."""
    return Counter(json.loads(c["request"])["prompt"] for c in bill["charges"])


def audit_queue(s):
    """Read the web server's database and the service's bill, and count everything that must be zero."""
    bill = s.bill()
    jobs = s.rows("SELECT * FROM jobs WHERE kind='picture'")
    per_job = Counter(c["key"].split("-")[0] for c in bill["charges"])
    ours = {r["send_key"]: r["cents"] for r in s.rows("SELECT * FROM ledger WHERE kind='charge'")}
    theirs = {c["key"]: c["cents"] for c in bill["charges"]}
    above = 0
    for p in s.rows("SELECT id, cap_cents FROM projects"):
        rows = s.rows("SELECT * FROM ledger WHERE project_id=? ORDER BY seq", p["id"])
        above += ledger.highest_commitment(rows) > p["cap_cents"]
    files = {f.name for f in (s.folder / "app" / "files").glob("*.png")}
    return {"pictures": len(jobs), "charges": len(bill["charges"]), "paid_more_than_once": sum(n > 1 for n in per_job.values()),
            "missing": sum(j["state"] != "done" or j["file"] not in files for j in jobs), "projects_above_cap": above,
            "ledger_equals_bill": ours == theirs, "faults": dict(Counter(f["kind"] for f in bill["faults"]))}
