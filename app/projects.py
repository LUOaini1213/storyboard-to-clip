"""What a person can do with a project: start it, answer, edit, draw, redo, raise the cap, stop.

Every function here runs inside one database transaction. Either all of it is saved, or nothing.
"""
from __future__ import annotations

import hashlib
import json
import uuid

from . import ledger
from .db import add_event

SHOTS = 4
MOVES = ("zoom in", "zoom out", "pan left", "pan right")
ACTIVE = ("queued", "sending", "drawing", "saving", "checking")


class NotNow(Exception):
    """The action does not fit the state of the project. Becomes HTTP 409."""


class NotFound(Exception):
    pass


def get_project(conn, project_id):
    row = conn.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
    if row is None:
        raise NotFound(f"no project {project_id}")
    return row


def set_state(conn, project_id, state, now, note=""):
    old = get_project(conn, project_id)
    if (old["state"], old["note"] or "") != (state, note):
        conn.execute("UPDATE projects SET state=?, note=? WHERE id=?", (state, note, project_id))
        add_event(conn, project_id, now, "project", state=state, note=note)


def emit_money(conn, project_id, now):
    spent, held = ledger.totals(conn, project_id)
    add_event(conn, project_id, now, "money", spent=spent, held=held,
              cap=get_project(conn, project_id)["cap_cents"])


def emit_job(conn, job_id, now, note=""):
    j = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    add_event(conn, j["project_id"], now, "job", job=j["id"], kind=j["kind"], shot=j["shot"], revision=j["revision"],
              state=j["state"], tries=j["tries"], wait_s=round(max(0.0, j["next_at"] - now), 1) if j["state"] == "queued" else 0,
              progress=j["progress"], reason=j["reason"] or "", file=j["file"] or "", draw_s=j["draw_s"], note=note)


def add_job(conn, project_id, kind, shot, revision, request, price, now):
    job_id = uuid.uuid4().hex[:12]
    conn.execute("INSERT INTO jobs(id, project_id, kind, shot, revision, state, request, price_cents, next_at, created_at)"
                 " VALUES(?,?,?,?,?,'queued',?,?,?,?)",
                 (job_id, project_id, kind, shot, revision, json.dumps(request, ensure_ascii=False), price, now, now))
    emit_job(conn, job_id, now)
    return job_id


def once(conn, key, body, now, action):
    """Run an action once per request key. The same request again gets the first reply back.

    This is what stops a double click, or a browser that repeats a request, from ordering twice.
    """
    body_hash = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
    row = conn.execute("SELECT * FROM requests WHERE key=?", (key,)).fetchone()
    if row:
        if row["body_hash"] != body_hash:
            raise NotNow("this request key was already used for a different request")
        return json.loads(row["reply"])
    reply = action()
    conn.execute("INSERT INTO requests VALUES(?,?,?,?)", (key, body_hash, json.dumps(reply), now))
    return reply


def create(conn, idea, cap_cents, about, now):
    project_id = uuid.uuid4().hex[:10]
    conn.execute("INSERT INTO projects(id, created_at, idea, state, cap_cents, note) VALUES(?,?,?,'asking',?,'')",
                 (project_id, now, idea, cap_cents))
    add_event(conn, project_id, now, "created", idea=idea, cap=cap_cents, price=about["price_cents"],
              backend=about["backend"], faults=about.get("faults", ""), money="simulated")
    add_event(conn, project_id, now, "project", state="asking", note="")
    add_job(conn, project_id, "questions", 0, 1, {}, 0, now)
    return project_id


def answer(conn, project_id, answers, now):
    p = get_project(conn, project_id)
    if p["state"] != "questions":
        raise NotNow("this project is not waiting for answers")
    questions = json.loads(p["questions"])
    pairs = [{"question": q, "answer": (answers[i] if i < len(answers) else "").strip()} for i, q in enumerate(questions)]
    conn.execute("UPDATE projects SET answers=? WHERE id=?", (json.dumps(pairs, ensure_ascii=False), project_id))
    add_event(conn, project_id, now, "answers", items=pairs)
    set_state(conn, project_id, "writing", now)
    add_job(conn, project_id, "storyboard", 0, 1, {}, 0, now)


def save_storyboard(conn, project_id, board, now, source=None):
    p = get_project(conn, project_id)
    if source is None and p["state"] != "storyboard":
        raise NotNow("the storyboard can only be changed before drawing starts")
    conn.execute("UPDATE projects SET storyboard=?, writer=COALESCE(?, writer) WHERE id=?",
                 (json.dumps(board, ensure_ascii=False), source, project_id))
    add_event(conn, project_id, now, "storyboard", source=source or "edited by hand", **board)


def picture_request(board, shot, settings, revision=1):
    seed = int(hashlib.sha256(board["title"].encode()).hexdigest()[:7], 16) + revision - 1
    return {"prompt": board["shots"][shot - 1]["prompt"], "width": settings.width, "height": settings.height,
            "steps": settings.steps, "seed": seed}


def start_drawing(conn, project_id, price, settings, now):
    p = get_project(conn, project_id)
    if p["state"] != "storyboard":
        raise NotNow("there is no storyboard waiting to be drawn")
    board = json.loads(p["storyboard"])
    for shot in range(1, SHOTS + 1):
        add_job(conn, project_id, "picture", shot, 1, picture_request(board, shot, settings), price, now)
    set_state(conn, project_id, "drawing", now)
    emit_money(conn, project_id, now)
    return {"shots": SHOTS, "price_cents": price * SHOTS, "money": "simulated"}


def latest(conn, project_id):
    """The newest version of each picture."""
    return conn.execute(
        """SELECT * FROM jobs j WHERE project_id=? AND kind='picture' AND revision=(
             SELECT MAX(revision) FROM jobs k WHERE k.project_id=j.project_id AND k.kind='picture' AND k.shot=j.shot)
           ORDER BY shot""", (project_id,)).fetchall()


def redo(conn, project_id, shot, prompt, price, settings, now):
    """Draw one picture again. This is a new purchase, and it is meant to be one."""
    p = get_project(conn, project_id)
    if p["state"] not in ("drawing", "done", "needs_person"):
        raise NotNow("this picture cannot be drawn again right now")
    last = next((j for j in latest(conn, project_id) if j["shot"] == shot), None)
    if last is None or last["state"] not in ("done", "failed"):
        raise NotNow("this picture is still being worked on")
    board = json.loads(p["storyboard"])
    if prompt:
        board["shots"][shot - 1]["prompt"] = prompt
        conn.execute("UPDATE projects SET storyboard=? WHERE id=?", (json.dumps(board, ensure_ascii=False), project_id))
        add_event(conn, project_id, now, "storyboard", source="edited by hand", **board)
    revision = last["revision"] + 1
    add_job(conn, project_id, "picture", shot, revision, picture_request(board, shot, settings, revision), price, now)
    set_state(conn, project_id, "drawing", now)
    return {"shot": shot, "revision": revision, "price_cents": price, "money": "simulated"}


def set_cap(conn, project_id, cap_cents, now):
    p = get_project(conn, project_id)
    spent, held = ledger.totals(conn, project_id)
    if cap_cents < spent + held:
        raise NotNow("the cap cannot be lower than what is already spent or on hold")
    conn.execute("UPDATE projects SET cap_cents=? WHERE id=?", (cap_cents, project_id))
    add_event(conn, project_id, now, "cap", old=p["cap_cents"], new=cap_cents)
    emit_money(conn, project_id, now)
    if p["state"] == "needs_budget" and cap_cents > p["cap_cents"]:
        for j in conn.execute("SELECT id FROM jobs WHERE project_id=? AND state='needs_budget'", (project_id,)).fetchall():
            conn.execute("UPDATE jobs SET state='queued', reason='', next_at=? WHERE id=?", (now, j["id"]))
            emit_job(conn, j["id"], now)
        set_state(conn, project_id, "drawing", now)


def stop(conn, project_id, now):
    """Stop buying. Pictures already sent are followed to their end, because they may be charged."""
    if get_project(conn, project_id)["state"] in ("done", "stopped", "stopping"):
        raise NotNow("there is nothing to stop")
    set_state(conn, project_id, "stopping", now)
    settle(conn, project_id, now)


def wind_down(conn, project_id, now):
    """In a project that is stopping, close every job that is not at the picture service."""
    for j in conn.execute("SELECT * FROM jobs WHERE project_id=? AND state IN "
                          "('queued','needs_budget','running','needs_person')", (project_id,)).fetchall():
        state, end = "stopped", now
        if j["state"] == "needs_person":
            ledger.charge(conn, project_id, j["id"], send_key(j), j["price_cents"], now, "counted as bought: no answer came")
        elif j["maybe_sent"]:
            state, end = "checking", None  # it may have been accepted: find out before closing it
        else:
            ledger.release(conn, project_id, j["id"], send_key(j), now, "stopped before it was sent")
        conn.execute("UPDATE jobs SET state=?, reason='', next_at=?, finished_at=? WHERE id=?", (state, now, end, j["id"]))
        emit_job(conn, j["id"], now)
        emit_money(conn, project_id, now)


def join_again(conn, project_id, now):
    p = get_project(conn, project_id)
    job = conn.execute("SELECT * FROM jobs WHERE project_id=? AND kind='clip' AND state='failed' ORDER BY revision DESC LIMIT 1",
                       (project_id,)).fetchone()
    if p["state"] != "failed" or job is None:
        raise NotNow("there is no failed clip to join again")
    conn.execute("UPDATE jobs SET state='queued', tries=0, reason='', next_at=? WHERE id=?", (now, job["id"]))
    emit_job(conn, job["id"], now)
    set_state(conn, project_id, "joining", now)


def decide(conn, job_id, action, now):
    """A person's answer when nobody can know whether a request was accepted.

    Both answers count the unknown picture as bought. The real cost can then only be lower.
    """
    j = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    if j is None:
        raise NotFound(f"no job {job_id}")
    if j["state"] != "needs_person":
        raise NotNow("this picture is not waiting for a decision")
    ledger.charge(conn, j["project_id"], j["id"], send_key(j), j["price_cents"], now, "counted as bought: no answer came")
    if action == "send_again":
        conn.execute("UPDATE jobs SET state='queued', key_no=key_no+1, maybe_sent=0, tries=0, provider_id=NULL, reason='',"
                     " next_at=? WHERE id=?", (now, job_id))
        set_state(conn, j["project_id"], "drawing", now)
    else:
        conn.execute("UPDATE jobs SET state='failed', reason='given up by a person', finished_at=? WHERE id=?", (now, job_id))
    emit_job(conn, job_id, now)
    emit_money(conn, j["project_id"], now)
    settle(conn, j["project_id"], now)


def send_key(job):
    """The key that goes with a request. It only changes when the last request is known to be over."""
    return f"{job['id']}-{job['key_no']}"


def settle(conn, project_id, now):
    """Work out the state of a project from the states of its pictures."""
    p = get_project(conn, project_id)
    if p["state"] not in ("drawing", "needs_budget", "needs_person", "stopping", "joining", "done"):
        return
    if p["state"] == "stopping":
        wind_down(conn, project_id, now)
    states = [j["state"] for j in latest(conn, project_id)]
    busy = any(s in ACTIVE for s in states)
    if p["state"] == "stopping":
        if not busy:
            set_state(conn, project_id, "stopped", now)
    elif "needs_budget" in states:
        set_state(conn, project_id, "needs_budget", now, p["note"] if p["state"] == "needs_budget" else "")
    elif busy:
        set_state(conn, project_id, "drawing", now)
    elif states and all(s == "done" for s in states):
        order_clip(conn, project_id, now)
    elif states:
        set_state(conn, project_id, "needs_person", now, "One or more pictures need a decision.")


def order_clip(conn, project_id, now):
    board = json.loads(get_project(conn, project_id)["storyboard"])
    request = {"title": board["title"], "shots": [
        {"file": j["file"], "caption": board["shots"][j["shot"] - 1]["caption"], "move": board["shots"][j["shot"] - 1]["move"]}
        for j in latest(conn, project_id)]}
    last = conn.execute("SELECT * FROM jobs WHERE project_id=? AND kind='clip' ORDER BY revision DESC LIMIT 1",
                        (project_id,)).fetchone()
    if last and json.loads(last["request"]) == request:
        return
    add_job(conn, project_id, "clip", 0, (last["revision"] if last else 0) + 1, request, 0, now)
    set_state(conn, project_id, "joining", now)
