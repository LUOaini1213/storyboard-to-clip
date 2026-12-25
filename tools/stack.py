"""Runs the real programs as separate processes: the picture service and the web server.

Tests and trials use this, so that a kill is a real kill of a real server process.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import uuid
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
QUICK = {"BACKOFF_FIRST_S": "0.1", "BACKOFF_MOST_S": "1", "POLL_S": "0.05", "REPLY_TIMEOUT_S": "0.5", "SETTLE_S": "0.2", "CLIP_WIDTH": "160"}


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Stack:
    def __init__(self, folder, plan=None, backend="stand-in", stand_in_s=0.05, keys=True, writer="template", settings=QUICK, price=4):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.plan_file = ""
        if plan:
            self.plan_file = str(self.folder / "faults.json")
            Path(self.plan_file).write_text(json.dumps(plan))
        self.backend, self.stand_in_s, self.keys, self.price = backend, stand_in_s, keys, price
        self.app_port, self.picture_port = free_port(), free_port()
        self.settings = {"WRITER": writer, "WORK_DIR": str(self.folder / "app"), "FAULTS": self.plan_file,
                         "PICTURE_URL": f"http://127.0.0.1:{self.picture_port}", **(settings or {})}
        self.http = httpx.Client(base_url=f"http://127.0.0.1:{self.app_port}", trust_env=False, timeout=10)
        self.pictures = httpx.Client(base_url=f"http://127.0.0.1:{self.picture_port}", trust_env=False, timeout=10)
        self.server = self.service = None
        self.kills = 0

    def _run(self, module, *args, **settings):
        env = dict(os.environ, PYTHONIOENCODING="utf8", **{f"S2C_{k}": str(v) for k, v in {**self.settings, **settings}.items()})
        log = open(self.folder / f"{module.split('.')[0]}.log", "a", encoding="utf8")
        # sys._base_executable is the program itself; the one in .venv only starts it as a child on Windows,
        # and killing that would leave the real server running.
        env["PYTHONPATH"] = os.pathsep.join([str(ROOT), *[p for p in sys.path if p.endswith("site-packages")]])
        return subprocess.Popen([sys._base_executable, "-m", module, *args], cwd=ROOT, env=env, stdout=log, stderr=log)

    def start_service(self, wait=True):
        args = ["--backend", self.backend, "--port", str(self.picture_port), "--folder", str(self.folder / "pictures"),
                "--price-cents", str(self.price), "--stand-in-seconds", str(self.stand_in_s), "--faults", self.plan_file]
        self.service = self._run("picture_service.main", *args, *([] if self.keys else ["--no-keys"]))
        if wait:
            self._wait(self.pictures, "/v1/about", self.service)

    def start_server(self, **settings):
        self.server = self._run("app.main", "--port", str(self.app_port), **settings)
        self._wait(self.http, "/api/health", self.server)

    def _wait(self, client, path, process, seconds=90):
        end = time.time() + seconds
        while time.time() < end:
            if process.poll() is not None:
                raise RuntimeError(f"the program stopped at once, see {self.folder}")
            try:
                client.get(path)
                return
            except httpx.HTTPError:
                time.sleep(0.05)
        raise TimeoutError(path)

    def start(self, **settings):
        self.start_service(wait=False)  # both at once: loading the libraries is the slow part
        self.start_server(**settings)
        self._wait(self.pictures, "/v1/about", self.service)
        return self

    def kill_server(self):
        """End the process at once. It gets no chance to save anything."""
        self.server.kill()
        self.server.wait(10)
        self.kills += 1

    def stop(self):
        for p in (self.server, self.service):
            if p and p.poll() is None:
                p.kill()
                p.wait(10)
        self.http.close()
        self.pictures.close()

    __enter__ = lambda self: self
    __exit__ = lambda self, *a: self.stop()

    # -- short words for the calls a page makes -----------------------------------------------

    def post(self, path, body=None, key=None):
        r = self.http.post(path, json=body if body is not None else {}, headers={"Idempotency-Key": key or uuid.uuid4().hex})
        r.raise_for_status()
        return r.json()

    def history(self, pid):
        return self.http.get(f"/api/projects/{pid}/history").json()

    def state(self, pid):
        return next(p["state"] for p in self.http.get("/api/projects").json() if p["id"] == pid)

    def until(self, check, seconds=30, what="condition"):
        end = time.time() + seconds
        while time.time() < end:
            value = check()
            if value:
                return value
            time.sleep(0.05)
        raise TimeoutError(f"{what} did not come true in {seconds} s")

    def until_state(self, pid, *states, seconds=30):
        return self.until(lambda: (s := self.state(pid)) in states and s, seconds, f"state {states}")

    def make_project(self, idea="a small red kite over a green hill", cap=20, draw=True):
        pid = self.post("/api/projects", {"idea": idea, "cap_cents": cap})["id"]
        self.until_state(pid, "questions")
        self.post(f"/api/projects/{pid}/answers", {"answers": ["children", "a calm morning"]})
        self.until_state(pid, "storyboard")
        if draw:
            self.post(f"/api/projects/{pid}/draw")
        return pid

    def bill(self):
        return self.pictures.get("/v1/bill").json()

    def rows(self, sql, *args):
        import sqlite3

        db = sqlite3.connect(self.folder / "app" / "app.db", timeout=10)
        db.row_factory = sqlite3.Row
        try:
            return [dict(r) for r in db.execute(sql, args)]
        finally:
            db.close()
