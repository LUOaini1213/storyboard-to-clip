"""The web server: a small JSON interface, a live event stream, and the page itself.

    python -m app.main --port 8100

It listens on this computer only (127.0.0.1).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import projects
from .clip import ClipMaker
from .config import ROOT, Settings
from .db import Database
from .engine import Engine
from .practice import wrap
from .providers.http_service import HttpPictureService
from .writer import BadText, check_text, make_writer

SITE = ROOT / "site"
FILE_NAME = re.compile(r"^[0-9a-f]{12}\.(png|mp4)$")


class OneServer:
    """Holds a lock on the work folder. The system drops it by itself when the process dies."""

    def __init__(self, folder: Path):
        folder.mkdir(parents=True, exist_ok=True)
        self.file = open(folder / "server.lock", "a+")
        try:
            if os.name == "nt":
                import msvcrt

                self.file.seek(0)
                msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(self.file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise SystemExit("another server is already using this work folder") from None

    def close(self):
        self.file.close()


class NewProject(BaseModel):
    idea: str = Field(min_length=3, max_length=300)
    cap_cents: int | None = Field(default=None, ge=0)


class Answers(BaseModel):
    answers: list[str] = Field(max_length=2)


class Shot(BaseModel):
    n: int
    caption: str = Field(min_length=1, max_length=80)
    prompt: str = Field(min_length=3, max_length=400)
    move: str


class Board(BaseModel):
    shots: list[Shot] = Field(min_length=projects.SHOTS, max_length=projects.SHOTS)


class Redo(BaseModel):
    prompt: str | None = Field(default=None, max_length=400)


class Cap(BaseModel):
    cap_cents: int = Field(ge=0)


class Decision(BaseModel):
    action: str = Field(pattern="^(send_again|give_up)$")


def create_app(settings: Settings, provider=None, writer=None, clip_maker=None) -> FastAPI:
    lock = OneServer(settings.work_dir)
    db = Database(settings.db_path)
    provider = provider or wrap(HttpPictureService(settings.picture_url, settings.reply_timeout_s), settings)
    engine = Engine(db, provider, settings, writer or make_writer(settings), clip_maker or ClipMaker(settings.clip_width))

    @asynccontextmanager
    async def lifespan(_):
        engine.start()
        yield
        await asyncio.to_thread(engine.shutdown)
        db.close()
        lock.close()

    app = FastAPI(title="Storyboard to clip", lifespan=lifespan)
    app.state.engine = engine
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])

    @app.exception_handler(projects.NotNow)
    async def not_now(_: Request, e):
        return JSONResponse({"detail": str(e)}, 409)

    @app.exception_handler(projects.NotFound)
    async def not_found(_: Request, e):
        return JSONResponse({"detail": str(e)}, 404)

    @app.exception_handler(BadText)
    async def bad_text(_: Request, e):
        return JSONResponse({"detail": str(e)}, 422)

    def act(action):
        with db.tx() as c:
            reply = action(c, engine.clock())
        engine.wake.set()
        return reply if reply is not None else {"ok": True}

    def paid(key, body, action):
        """For every request that spends: it needs a key, and it is carried out once per key."""
        if not key or not 8 <= len(key) <= 100:
            raise HTTPException(400, "this request needs an Idempotency-Key header")
        return act(lambda c, now: projects.once(c, key, body, now, lambda: action(c, now)))

    def service():
        about = engine.about or engine._read_about()
        if not about:
            raise HTTPException(503, "The picture service is not running.")
        return about

    def cap_ok(cap):
        if cap > settings.highest_cap_cents:
            raise HTTPException(422, f"the highest cap here is {settings.highest_cap_cents} simulated cents")
        return cap

    @app.get("/api/health")
    def health():
        about = engine.about or engine._read_about()
        return {"money": "simulated", "picture_service": about or None, "writer": "local language model" if engine.writer.heavy else "template",
                "default_cap_cents": settings.default_cap_cents, "highest_cap_cents": settings.highest_cap_cents, "server_pid": os.getpid()}

    @app.get("/api/projects")
    def list_projects():
        return db.all("SELECT id, created_at, idea, state FROM projects ORDER BY created_at DESC LIMIT 50")

    @app.post("/api/projects", status_code=201)
    def new_project(body: NewProject, idempotency_key: str | None = Header(default=None)):
        check_text(body.idea)
        about = service()
        cap = cap_ok(settings.default_cap_cents if body.cap_cents is None else body.cap_cents)
        return paid(idempotency_key, ["new", body.model_dump()], lambda c, now: {"id": projects.create(c, body.idea.strip(), cap, about, now)})

    @app.post("/api/projects/{pid}/answers")
    def answers(pid: str, body: Answers):
        check_text(" ".join(body.answers))
        return act(lambda c, now: projects.answer(c, pid, [a[:200] for a in body.answers], now))

    @app.put("/api/projects/{pid}/storyboard")
    def storyboard(pid: str, body: Board):
        for s in body.shots:
            check_text(f"{s.prompt} {s.caption}")
            if s.move not in projects.MOVES:
                raise HTTPException(422, f"unknown camera move {s.move!r}")

        def save(c, now):
            old = json.loads(projects.get_project(c, pid)["storyboard"] or "{}")
            projects.save_storyboard(c, pid, {**old, "shots": [s.model_dump() for s in body.shots]}, now)

        return act(save)

    @app.post("/api/projects/{pid}/draw")
    def draw(pid: str, idempotency_key: str | None = Header(default=None)):
        price = service()["price_cents"]
        return paid(idempotency_key, ["draw", pid], lambda c, now: projects.start_drawing(c, pid, price, settings, now))

    @app.post("/api/projects/{pid}/shots/{shot}/redo")
    def redo(pid: str, shot: int, body: Redo, idempotency_key: str | None = Header(default=None)):
        check_text(body.prompt or "")
        price = service()["price_cents"]
        return paid(idempotency_key, ["redo", pid, shot, body.prompt],
                    lambda c, now: projects.redo(c, pid, shot, body.prompt, price, settings, now))

    @app.post("/api/projects/{pid}/cap")
    def cap(pid: str, body: Cap):
        return act(lambda c, now: projects.set_cap(c, pid, cap_ok(body.cap_cents), now))

    @app.post("/api/projects/{pid}/stop")
    def stop(pid: str):
        return act(lambda c, now: projects.stop(c, pid, now))

    @app.post("/api/projects/{pid}/join")
    def join(pid: str):
        return act(lambda c, now: projects.join_again(c, pid, now))

    @app.post("/api/jobs/{job}/decide")
    def decide(job: str, body: Decision):
        return act(lambda c, now: projects.decide(c, job, body.action, now))

    @app.get("/api/projects/{pid}/history")
    def history(pid: str):
        return read_events(pid, 0)

    def read_events(pid, after):
        rows = db.all("SELECT seq, at, type, data FROM events WHERE project_id=? AND seq>? ORDER BY seq", pid, after)
        return [{"seq": r["seq"], "at": r["at"], "type": r["type"], **json.loads(r["data"])} for r in rows]

    @app.get("/api/projects/{pid}/events")
    async def events(pid: str, request: Request, last_event_id: str | None = Header(default=None)):
        """Every event since the start, then the new ones as they happen.

        The browser reconnects by itself after a server stop and says which event it saw last.
        """
        with db.lock:
            projects.get_project(db.conn, pid)
        after = int(last_event_id) if (last_event_id or "").isdigit() else 0

        async def stream():
            seen, quiet = after, 0
            yield "retry: 1000\n\n"
            while not engine.stopping.is_set() and not await request.is_disconnected():
                new = read_events(pid, seen)
                for e in new:
                    seen = e["seq"]
                    yield f"id: {seen}\ndata: {json.dumps(e, ensure_ascii=False)}\n\n"
                quiet = 0 if new else quiet + 1
                if quiet and quiet % 60 == 0:
                    yield ": still here\n\n"
                await asyncio.sleep(0.25)

        return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-store"})

    @app.get("/files/{name}")
    def file(name: str):
        if not FILE_NAME.match(name) or not (settings.files_dir / name).exists():
            raise HTTPException(404, "no such file")
        return FileResponse(settings.files_dir / name)

    @app.get("/", response_class=HTMLResponse)
    def page():
        html = (SITE / "index.html").read_text(encoding="utf8")
        return html.replace('data-mode="replay"', 'data-mode="live"')

    if SITE.exists():
        app.mount("/", StaticFiles(directory=SITE), name="site")
    return app


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--port", type=int, default=8100)
    a = p.parse_args()
    uvicorn.run(create_app(Settings()), host="127.0.0.1", port=a.port, log_level="warning", timeout_graceful_shutdown=3)


if __name__ == "__main__":
    sys.exit(main())
