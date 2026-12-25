import json
import random
import sys
import threading
import time
from pathlib import Path

import pytest
import uvicorn

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import ledger, projects  # noqa: E402
from app.config import Settings  # noqa: E402
from app.db import Database  # noqa: E402
from app.engine import Engine  # noqa: E402
from app.practice import SendsTwice  # noqa: E402
from app.providers.http_service import HttpPictureService  # noqa: E402
from app.writer import TemplateWriter  # noqa: E402
from picture_service.backends import StandInBackend  # noqa: E402
from picture_service.faults import FaultPlan  # noqa: E402
from picture_service.main import create_app as create_service  # noqa: E402
from picture_service.store import Store  # noqa: E402
from tools.stack import Stack, free_port  # noqa: E402

BOARD = {"title": "A red kite", "subject": "a red kite", "look": "soft light", "shots": [
    {"n": i + 1, "caption": f"Picture {i + 1}", "prompt": f"a red kite, scene {i + 1}", "move": "zoom in"} for i in range(4)]}


class Service:
    """The real picture service on a real port, inside a thread of the test."""

    def __init__(self, folder, rules=(), keys=True, seconds=0.02, backend=None, port=None):
        plan = folder / "plan.json"
        plan.write_text(json.dumps({"rules": list(rules)}))
        self.port = port or free_port()
        self.store = Store(folder / "pictures", 4, keys)
        self.app = create_service(self.store, backend or StandInBackend(seconds), FaultPlan(self.store, str(plan)))
        self.server = uvicorn.Server(uvicorn.Config(self.app, host="127.0.0.1", port=self.port, log_level="error"))
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        while not self.server.started:
            time.sleep(0.01)

    def stop(self):
        self.app.state.artist.stopping = True
        self.server.should_exit = self.server.force_exit = True
        self.thread.join(5)


class QuickClip:
    def make(self, request, folder, name):
        (Path(folder) / name).write_bytes(b"clip")
        return 11.6


class Rig:
    """The real engine and the real HTTP client. The test moves the engine on step by step."""

    def __init__(self, folder, rules=(), keys=True, twice_at=(), backend=None, seconds=0.02, writer=None, **settings):
        self.folder = folder
        self.service = Service(folder, rules, keys, seconds, backend)
        defaults = dict(work_dir=folder / "app", picture_url=f"http://127.0.0.1:{self.service.port}", backoff_first_s=0.05,
                        backoff_most_s=0.4, poll_s=0.01, settle_s=0.1, max_in_flight=2, max_tries=6,
                        # Long enough for an honest answer on a busy computer. The silent faults last 2 seconds.
                        reply_timeout_s=1.0)
        self.settings = Settings(**{**defaults, **settings})
        self.provider = HttpPictureService(self.settings.picture_url, self.settings.reply_timeout_s)
        if twice_at:
            self.provider = SendsTwice(self.provider, twice_at, folder / "twice.json")
        self.db = Database(self.settings.db_path)
        self.writer = writer or TemplateWriter()
        self.engine = Engine(self.db, self.provider, self.settings, self.writer, QuickClip(), rng=random.Random(1))
        self.engine.recover()

    def do(self, action, *args, **more):
        with self.db.tx() as c:
            return action(c, *args, now=self.engine.clock(), **more)

    def project(self, cap=20, draw=True):
        """A project with a storyboard, ready to be drawn."""
        pid = self.do(projects.create, "a red kite", cap, {"price_cents": 4, "backend": "stand-in"})
        with self.db.tx() as c:
            c.execute("UPDATE jobs SET state='done' WHERE project_id=?", (pid,))
            projects.save_storyboard(c, pid, BOARD, self.engine.clock(), source="template")
            projects.set_state(c, pid, "storyboard", self.engine.clock())
        if draw:
            self.do(projects.start_drawing, pid, 4, self.settings)
        return pid

    def state(self, pid):
        return self.db.one("SELECT state FROM projects WHERE id=?", pid)["state"]

    def run_until(self, check, seconds=15):
        end = time.time() + seconds
        while time.time() < end:
            self.engine.tick()
            if check():
                return
            time.sleep(0.005)
        raise AssertionError(f"not reached in {seconds} s: " + str(self.jobs()))

    def run_to(self, pid, *states, seconds=15):
        self.run_until(lambda: self.state(pid) in states, seconds)
        return self.state(pid)

    def jobs(self, kind="picture"):
        return self.db.all("SELECT * FROM jobs WHERE kind=? ORDER BY shot, revision", kind)

    def money(self, pid):
        with self.db.lock:
            return ledger.totals(self.db.conn, pid)

    def bill(self):
        return self.service.store.bill()

    def submits(self):
        return self.service.store.submits()

    def check_books(self):
        """Our ledger and the service's bill must hold the same keys and the same amounts."""
        ours = {r["send_key"]: r["cents"] for r in self.db.all("SELECT * FROM ledger WHERE kind='charge' AND note IS NULL")}
        assert ours == {b["key"]: b["cents"] for b in self.bill()}

    def close(self):
        self.engine.shutdown()
        self.db.close()
        self.service.stop()


@pytest.fixture
def make_rig(tmp_path):
    rigs = []

    def make(**kw):
        folder = tmp_path / str(len(rigs))
        folder.mkdir()
        rigs.append(Rig(folder, **kw))
        return rigs[-1]

    yield make
    for r in rigs:
        r.close()


@pytest.fixture
def stack(tmp_path):
    """The two real programs as real processes."""
    made = []

    def make(name="s", **kw):
        made.append(Stack(tmp_path / name, **kw))
        return made[-1]

    yield make
    for s in made:
        s.stop()
