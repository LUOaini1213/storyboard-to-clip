"""Faults switched on by hand, to see what the job engine does with them.

A plan is a JSON file. Each rule says where it strikes and at which call numbers:

    {"label": "...", "rules": [
      {"on": "submit", "kind": "rate_limit",  "at": [2, 9], "retry_after_s": 3},
      {"on": "submit", "kind": "lost_reply",  "at": [5],    "delay_s": 8},
      {"on": "submit", "kind": "lost_request","at": [7],    "delay_s": 8},
      {"on": "draw",   "kind": "draw_fails",  "at": [4]},
      {"on": "status", "kind": "no_answer",   "at": [30],   "delay_s": 8}]}

"rate" with "seed" can be used in place of "at"; the draws then come from a fixed random list.
The service answers with a real HTTP 429, or really stays silent past the caller's time limit.

    lost_reply     the request IS accepted, but the answer comes too late
    lost_request   the request is NOT accepted, and no answer comes in time
    broken_reply   the request IS accepted, but the answer is a web page that cannot be read

A rate limit can also carry "retry_after": any text, for example a date, which HTTP allows.
"""
from __future__ import annotations

import json
import random
import time
from pathlib import Path


class FaultPlan:
    def __init__(self, store, path: str = ""):
        self.store = store
        plan = json.loads(Path(path).read_text(encoding="utf8")) if path else {}
        self.label = plan.get("label", "")
        self.rules = plan.get("rules", [])

    def __bool__(self):
        return bool(self.rules)

    def strike(self, point: str, about: str = ""):
        """Count one call at this point and return the rule that hits it, if any.

        The count lives in the database, so stopping the service does not start the plan again.
        """
        if not self.rules:
            return None
        n = self.store.count(point)
        for i, rule in enumerate(self.rules):
            if rule["on"] != point:
                continue
            if "at" in rule:
                hit = n in rule["at"]
            else:
                hit = random.Random(f"{rule['seed']}|{i}|{n}").random() < rule["rate"]
            if hit:
                self.store.log_fault(point, n, rule["kind"], about, time.time())
                return rule
        return None
