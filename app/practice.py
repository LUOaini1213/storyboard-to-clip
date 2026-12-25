"""Faults on our side of the wire, switched on for a trial: the same request sent twice.

A plan file (the same one the picture service reads) may hold {"send_twice_at": [3, 8]}.
Those submits then really go over the network twice, as a repeating proxy would do it.
"""
from __future__ import annotations

import json
from pathlib import Path

from .providers.base import ProviderError


class SendsTwice:
    def __init__(self, inner, at, log_file):
        self.inner, self.at, self.log_file, self.n = inner, set(at), Path(log_file), 0
        if self.log_file.exists():
            self.n = json.loads(self.log_file.read_text())["submits"]

    def __getattr__(self, name):
        return getattr(self.inner, name)

    def submit(self, request, key):
        self.n += 1
        self.log_file.parent.mkdir(parents=True, exist_ok=True)
        self.log_file.write_text(json.dumps({"submits": self.n}))
        first = self.inner.submit(request, key)
        if self.n in self.at:
            try:
                self.inner.submit(request, key)
            except ProviderError:
                pass  # the first one was accepted, and that answer is the one that counts
        return first


def wrap(provider, settings):
    if not settings.faults_file:
        return provider
    plan = json.loads(Path(settings.faults_file).read_text(encoding="utf8"))
    if not plan.get("send_twice_at"):
        return provider
    return SendsTwice(provider, plan["send_twice_at"], settings.work_dir / "send_twice.json")
