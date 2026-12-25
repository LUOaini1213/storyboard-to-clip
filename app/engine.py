"""The job engine: a queue that survives a stop, retries with growing waits, and never pays twice.

A picture moves through these states. Each arrow is one saved database transaction.

    queued -> sending -> drawing -> saving -> done
       ^         |          |
       +--retry--+----------+           also: needs_budget, needs_person, failed, checking, stopped

The two rules that keep the money right:
  1. The hold and the state "sending" are saved BEFORE the request leaves. After a crash we
     therefore always know that a request may be out there, and its money still counts.
  2. The request key changes only after the service has told us that the last try is over.
     After silence we send the same key again, and the service gives back the same picture.
"""
from __future__ import annotations

import io
import json
import logging
import os
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from PIL import Image, ImageStat

from . import ledger, projects
from .db import add_event
from .projects import emit_job, emit_money, send_key, settle
from .providers.base import Busy, NoAnswer, NotSent, PictureRequest, Refused, Unsure

log = logging.getLogger("engine")


class Engine:
    def __init__(self, db, provider, settings, writer, clip_maker, clock=time.time, rng=None):
        self.db, self.provider, self.settings = db, provider, settings
        self.writer, self.clip_maker = writer, clip_maker
        self.clock, self.rng = clock, rng or random.Random()
        self.about: dict = {}
        self.no_sends_before = 0.0
        self.busy_in_a_row = 0
        self.local: dict[str, object] = {}
        self.pool = ThreadPoolExecutor(2, thread_name_prefix="local-job")
        self.wake, self.stopping = threading.Event(), threading.Event()
        self.thread = None

    # -- running ---------------------------------------------------------------------------

    def start(self):
        self.recover()
        self.thread = threading.Thread(target=self._loop, daemon=True, name="engine")
        self.thread.start()

    def shutdown(self):
        self.stopping.set()
        self.wake.set()
        if self.thread:
            self.thread.join(30)
        self.pool.shutdown(wait=True)

    def _loop(self):
        while not self.stopping.is_set():
            try:
                did_something = self.tick()
            except Exception:
                log.exception("engine step failed")
                did_something = False
            if not did_something:
                self.wake.wait(self.settings.poll_s / 2)
                self.wake.clear()

    def tick(self) -> bool:
        """One round. Returns True if it moved something on."""
        moved = self._start_local_jobs()
        for state, step in (("drawing", self._follow), ("saving", self._save), ("checking", self._check)):
            for job in self._due(state):
                try:
                    moved |= step(job)
                except Exception:  # one broken job must not hold up the others
                    log.exception("job %s failed in state %s", job["id"], state)
                    self._later(job, 5)
        return self._send_next() or moved

    def recover(self):
        """After a start: put every half-done step back to the last point that is known to be safe."""
        self._read_about()
        now = self.clock()
        with self.db.tx() as c:
            for j in c.execute("SELECT * FROM jobs WHERE state='running'").fetchall():
                c.execute("UPDATE jobs SET state='queued', next_at=? WHERE id=?", (now, j["id"]))
            for j in c.execute("SELECT * FROM jobs WHERE state='sending'").fetchall():
                # The request may be out there. This is not the job's fault, so it does not use up a try.
                # keys_ok was saved with the job: the picture service may be off right now, and guessing could buy twice.
                reason, state, provider_id = "the server stopped while this request was being sent", "queued", None
                if not j["keys_ok"]:
                    try:
                        provider_id = self.provider.lookup(send_key(j))  # the answer may have reached this computer
                    except NoAnswer:
                        pass
                    state = "drawing" if provider_id else "needs_person"
                self._move(c, j, "sending", state=state, maybe_sent=1, provider_id=provider_id, next_at=now, reason=reason)
            for p in c.execute("SELECT DISTINCT project_id FROM jobs WHERE state IN "
                               "('queued','drawing','saving','checking','needs_budget','needs_person')").fetchall():
                add_event(c, p["project_id"], now, "restart")
                settle(c, p["project_id"], now)

    def _read_about(self):
        try:
            self.about = self.provider.about()
        except NoAnswer:
            self.about = {}
        return self.about

    def checkpoint(self, name):
        """A place where a test can freeze the server and then kill it. Does nothing in normal use."""
        if self.settings.pause_at == name:
            (self.settings.work_dir / f"paused_at_{name}").write_text(str(os.getpid()))
            time.sleep(3600)

    # -- helpers ---------------------------------------------------------------------------

    def _due(self, state):
        return self.db.all("SELECT * FROM jobs WHERE kind='picture' AND state=? AND next_at<=? ORDER BY next_at", state, self.clock())

    def _move(self, c, job, from_state, note="", **fields):
        """Change a job, but only if it is still in the state we saw. Then tell the page."""
        sets = ", ".join(f"{k}=?" for k in fields)
        done = c.execute(f"UPDATE jobs SET {sets} WHERE id=? AND state=?", (*fields.values(), job["id"], from_state)).rowcount
        if done:
            emit_job(c, job["id"], self.clock(), note)
        return bool(done)

    def _wait_s(self, tries):
        s = self.settings
        longest = min(s.backoff_most_s, s.backoff_first_s * 2 ** max(0, tries - 1))
        return longest * self.rng.uniform(0.5, 1.0)

    # -- sending ---------------------------------------------------------------------------

    def _writer_wants_memory(self):
        return self.writer.heavy and self.db.one(
            "SELECT 1 FROM jobs WHERE kind IN ('questions','storyboard') AND state IN ('queued','running') LIMIT 1") is not None

    def _send_next(self) -> bool:
        now = self.clock()
        if now < self.no_sends_before or self._writer_wants_memory():
            return False
        if not self.about and not self._read_about():
            return False
        with self.db.tx() as c:
            in_flight = c.execute("SELECT COUNT(*) FROM jobs WHERE kind='picture' AND state IN ('sending','drawing')").fetchone()[0]
            if in_flight >= self.settings.max_in_flight:
                return False
            job = c.execute(
                """SELECT j.* FROM jobs j JOIN projects p ON p.id=j.project_id
                   WHERE j.kind='picture' AND j.state='queued' AND j.next_at<=? AND (p.state='drawing' OR EXISTS(
                     SELECT 1 FROM ledger h WHERE h.send_key = j.id || '-' || j.key_no AND h.kind='hold'))
                   ORDER BY j.created_at, j.shot LIMIT 1""", (now,)).fetchone()
            if job is None:
                return False
            try:
                ledger.hold(c, job["project_id"], job["id"], send_key(job), job["price_cents"], now)
            except ledger.OverCap as e:
                self._ask_for_budget(c, job, e, now)
                return True
            self._move(c, job, "queued", state="sending", sent_at=now, reason="", keys_ok=int(self.provider.accepts_keys))
            emit_money(c, job["project_id"], now)
        self._send(job)
        return True

    def _ask_for_budget(self, c, job, over, now):
        """Not enough money left: stop this project's queue and ask.

        A picture that already has a hold is not touched. Its money is set aside, so it may go on.
        """
        waiting = [j for j in c.execute("SELECT * FROM jobs WHERE project_id=? AND kind='picture' AND state='queued'",
                                        (job["project_id"],)).fetchall() if not ledger.has_hold(c, send_key(j))]
        for j in waiting:
            self._move(c, j, "queued", state="needs_budget", reason="the spending cap is reached")
        needed = over.spent + over.held + sum(j["price_cents"] for j in waiting)
        projects.set_state(c, job["project_id"], "needs_budget", now, f"{needed}")

    def _send(self, job):
        key = send_key(job)
        self.checkpoint("before_send")
        try:
            provider_id = self.provider.submit(PictureRequest(**json.loads(job["request"])), key)
        except Busy as e:
            self.busy_in_a_row += 1
            wait = max(e.retry_after_s, self._wait_s(self.busy_in_a_row))
            self.no_sends_before = self.clock() + wait
            with self.db.tx() as c:
                self._move(c, job, "sending", state="queued", next_at=self.clock() + wait,
                           reason="the picture service is busy")
                settle(c, job["project_id"], self.clock())
            return
        except NotSent:
            self.about = {}
            with self.db.tx() as c:
                self._try_again(c, job, "sending", "the picture service cannot be reached")
            return
        except Refused as e:
            with self.db.tx() as c:
                ledger.release(c, job["project_id"], job["id"], key, self.clock(), "refused")
                self._move(c, job, "sending", state="failed", reason=f"refused: {e}", finished_at=self.clock())
                emit_money(c, job["project_id"], self.clock())
                settle(c, job["project_id"], self.clock())
            return
        except Exception as e:  # Unsure, or an error nobody planned for. The request may be out there, so both are silence.
            if not isinstance(e, Unsure):
                log.exception("sending picture %s failed in an unexpected way", job["id"])
            with self.db.tx() as c:
                self._after_silence(c, job, self.clock(), f"no answer to the request ({e})")
            return
        self.busy_in_a_row = 0
        self.checkpoint("after_send")
        with self.db.tx() as c:
            self._move(c, job, "sending", state="drawing", provider_id=provider_id, maybe_sent=1, next_at=self.clock())

    def _after_silence(self, c, job, now, reason):
        """The request may or may not have been accepted. What is safe depends on the service."""
        if self.provider.accepts_keys:
            self._try_again(c, job, "sending", reason, maybe_sent=1)
            return
        self._move(c, job, "sending", state="needs_person", maybe_sent=1,
                   reason=f"{reason}; this service cannot tell us if it accepted the request")
        settle(c, job["project_id"], now)

    def _try_again(self, c, job, from_state, reason, **fields):
        """Back into the queue with a longer wait, or give up after the last try."""
        now, tries = self.clock(), job["tries"] + 1
        maybe_sent = fields.get("maybe_sent", job["maybe_sent"])
        if tries < self.settings.max_tries:
            self._move(c, job, from_state, state="queued", tries=tries, next_at=now + self._wait_s(tries), reason=reason, **fields)
        elif maybe_sent:
            self._move(c, job, from_state, state="needs_person", tries=tries, reason=f"{reason}; tried {tries} times", **fields)
        else:
            ledger.release(c, job["project_id"], job["id"], send_key(job), now, "gave up, nothing was bought")
            self._move(c, job, from_state, state="failed", tries=tries, reason=f"{reason}; tried {tries} times",
                       finished_at=now, **fields)
            emit_money(c, job["project_id"], now)
        settle(c, job["project_id"], now)

    # -- following -------------------------------------------------------------------------

    def _follow(self, job) -> bool:
        now = self.clock()
        try:
            status = self.provider.query(job["provider_id"])
        except NoAnswer:
            # Asking costs nothing. Wait a little and ask again; never send a new request for this.
            self._later(job, 4 * self.settings.poll_s)
            return False
        if status.state in ("waiting", "drawing"):
            with self.db.tx() as c:
                if status.progress != job["progress"]:
                    self._move(c, job, "drawing", progress=status.progress, next_at=now + self.settings.poll_s)
                else:
                    c.execute("UPDATE jobs SET next_at=? WHERE id=?", (now + self.settings.poll_s, job["id"]))
                if now - job["sent_at"] > self.settings.slow_job_s and job["reason"] != "slow":
                    self._move(c, job, "drawing", note="This picture is taking very long. It is still being followed.", reason="slow")
            return False
        project, key = job["project_id"], send_key(job)
        if status.state == "finished":
            self.checkpoint("provider_finished")
            with self.db.tx() as c:
                ledger.charge(c, project, job["id"], key, status.cost_cents, now)
                self._move(c, job, "drawing", state="saving", progress=1.0, draw_s=status.draw_s, next_at=now, reason="")
                emit_money(c, project, now)
            return True
        with self.db.tx() as c:
            if status.state == "failed":
                # The service says this one is over and cost nothing, so a new key is safe.
                ledger.release(c, project, job["id"], key, now, "the drawing failed")
                self._try_again(c, job, "drawing", status.error or "the drawing failed", key_no=job["key_no"] + 1,
                                maybe_sent=0, provider_id=None, progress=0.0)
                emit_money(c, project, now)
            elif job["keys_ok"]:
                self._try_again(c, job, "drawing", "the service does not know this picture any more", provider_id=None)
            else:
                self._move(c, job, "drawing", state="needs_person", reason="the service does not know this picture any more")
                settle(c, project, now)
        return True

    def _later(self, job, seconds):
        with self.db.tx() as c:
            c.execute("UPDATE jobs SET next_at=? WHERE id=?", (self.clock() + seconds, job["id"]))

    def _save(self, job) -> bool:
        """The picture is paid for. Fetching is free, so repeat it until the file is safely here."""
        try:
            data = self.provider.fetch(job["provider_id"])
            image = Image.open(io.BytesIO(data))
            image.load()
        except (NoAnswer, OSError):
            self._later(job, 4 * self.settings.poll_s)
            return False
        now, name = self.clock(), f"{job['id']}.png"
        blank = max(ImageStat.Stat(image.convert("RGB")).stddev) < 2.0
        self.settings.files_dir.mkdir(parents=True, exist_ok=True)
        part = self.settings.files_dir / f"{name}.part"
        part.write_bytes(data)
        os.replace(part, self.settings.files_dir / name)
        self.checkpoint("file_written")
        with self.db.tx() as c:
            if blank:
                self._move(c, job, "saving", state="failed", file=name, finished_at=now,
                           reason="the picture came back blank; it was charged")
            else:
                self._move(c, job, "saving", state="done", file=name, finished_at=now)
            settle(c, job["project_id"], now)
        return True

    def _check(self, job) -> bool:
        """After a stop: find out whether a request with no answer was accepted."""
        now = self.clock()
        if now - job["sent_at"] < self.settings.reply_timeout_s + self.settings.settle_s:
            return False
        try:
            found = self.provider.lookup(send_key(job)) if job["keys_ok"] else job["provider_id"]
        except NoAnswer:
            self._later(job, 4 * self.settings.poll_s)
            return False
        with self.db.tx() as c:
            if found:
                self._move(c, job, "checking", state="drawing", provider_id=found, next_at=now)
            else:
                ledger.release(c, job["project_id"], job["id"], send_key(job), now, "never accepted")
                self._move(c, job, "checking", state="stopped", finished_at=now)
                emit_money(c, job["project_id"], now)
                settle(c, job["project_id"], now)
        return True

    # -- work done on this computer (free): questions, storyboard, joining the clip ------------

    def _start_local_jobs(self) -> bool:
        started = False
        for job in self.db.all("SELECT * FROM jobs WHERE kind!='picture' AND state='queued' AND next_at<=? ORDER BY created_at", self.clock()):
            group = "clip" if job["kind"] == "clip" else "writer"
            if group in self.local:
                continue
            if group == "writer" and self.writer.heavy:
                # The two models do not fit in memory together: let the pictures in flight finish first.
                if self.db.one("SELECT 1 FROM jobs WHERE kind='picture' AND state IN ('sending','drawing') LIMIT 1"):
                    continue
            with self.db.tx() as c:
                if not self._move(c, job, "queued", state="running", sent_at=self.clock()):
                    continue
            self.local[group] = job["id"]
            self.pool.submit(self._run_local, group, job)
            started = True
        return started

    def _run_local(self, group, job):
        try:
            project = self.db.one("SELECT * FROM projects WHERE id=?", job["project_id"])
            if job["kind"] == "clip":
                name = f"{job['id']}.mp4"
                seconds = self.clip_maker.make(json.loads(job["request"]), self.settings.files_dir, name)
                finish = lambda c, now: self._clip_done(c, job, name, seconds, now)
            else:
                if self.writer.heavy:
                    self.provider.free_memory()
                if job["kind"] == "questions":
                    items, source = self.writer.questions(project["idea"])
                    finish = lambda c, now: self._questions_done(c, job, items, source, now)
                else:
                    board, source = self.writer.storyboard(project["idea"], json.loads(project["answers"] or "[]"))
                    finish = lambda c, now: self._storyboard_done(c, job, board, source, now)
            with self.db.tx() as c:
                if self._move(c, job, "running", state="done", finished_at=self.clock(), progress=1.0):
                    finish(c, self.clock())
        except Exception as e:
            log.exception("local job failed")
            with self.db.tx() as c:
                tries = job["tries"] + 1
                again = tries < 3
                self._move(c, job, "running", state="queued" if again else "failed", tries=tries,
                           next_at=self.clock() + self._wait_s(tries), reason=str(e)[:200])
                if not again:
                    projects.set_state(c, job["project_id"], "failed", self.clock(), f"{job['kind']}: {str(e)[:200]}")
        finally:
            self.local.pop(group, None)
            self.wake.set()

    def _questions_done(self, c, job, items, source, now):
        c.execute("UPDATE projects SET questions=?, writer=? WHERE id=?", (json.dumps(items), source, job["project_id"]))
        add_event(c, job["project_id"], now, "questions", items=items, source=source)
        projects.set_state(c, job["project_id"], "questions", now)

    def _storyboard_done(self, c, job, board, source, now):
        projects.save_storyboard(c, job["project_id"], board, now, source=source)
        projects.set_state(c, job["project_id"], "storyboard", now)

    def _clip_done(self, c, job, name, seconds, now):
        c.execute("UPDATE jobs SET file=? WHERE id=?", (name, job["id"]))
        newest = c.execute("SELECT MAX(revision) FROM jobs WHERE project_id=? AND kind='clip'", (job["project_id"],)).fetchone()[0]
        if newest == job["revision"]:
            add_event(c, job["project_id"], now, "clip", file=name, seconds=seconds)
            projects.set_state(c, job["project_id"], "done", now)
