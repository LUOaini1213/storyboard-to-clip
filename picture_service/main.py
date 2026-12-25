"""The picture service. It takes requests, draws one picture at a time and keeps its own bill.

    python -m picture_service.main --backend local-image-model --port 8101
    python -m picture_service.main --backend stand-in --faults plan.json

It is a separate program so that stopping the web server does not stop a picture that is being
drawn, just as stopping your computer would not stop a job at a cloud service.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import threading
import time
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from pydantic import BaseModel, Field

from .backends import make
from .faults import FaultPlan
from .store import Store


class PictureIn(BaseModel):
    prompt: str = Field(min_length=3, max_length=600)
    width: int = Field(ge=256, le=768, multiple_of=64)
    height: int = Field(ge=256, le=768, multiple_of=64)
    steps: int = Field(ge=1, le=8)
    seed: int = Field(ge=0, lt=2**31)


class Artist(threading.Thread):
    """Draws the waiting pictures one after another."""

    def __init__(self, store: Store, backend, faults: FaultPlan, idle_s: float):
        super().__init__(daemon=True)
        self.store, self.backend, self.faults, self.idle_s = store, backend, faults, idle_s
        self.progress: dict[str, float] = {}
        self.wake, self.stopping = threading.Event(), False
        self.model_lock = threading.Lock()
        self.last_used = time.monotonic()

    def run(self):
        while not self.stopping:
            row = self.store.take_next()
            if row is None:
                if self.idle_s and time.monotonic() - self.last_used > self.idle_s:
                    self.free_memory()
                    self.last_used = time.monotonic()
                self.wake.wait(0.05)
                self.wake.clear()
                continue
            with self.model_lock:
                self.draw(row)
            self.last_used = time.monotonic()

    def draw(self, row):
        r, picture_id = json.loads(row["request"]), row["id"]
        start = time.perf_counter()
        try:
            image = self.backend.draw(r["prompt"], r["width"], r["height"], r["steps"], r["seed"],
                                      lambda f: self.progress.__setitem__(picture_id, f))
            if self.faults.strike("draw", picture_id):
                raise RuntimeError("the drawing failed (a fault switched on for this run)")
            name = f"{picture_id}.png"
            image.save(self.store.folder / name)
            self.store.finish(picture_id, name, round(time.perf_counter() - start, 2))
        except Exception as e:  # a failed drawing must never stop the queue
            self.store.fail(picture_id, str(e)[:300])

    def free_memory(self):
        with self.model_lock:
            self.backend.unload()


def create_app(store: Store, backend, faults: FaultPlan, idle_s: float = 0) -> FastAPI:
    app = FastAPI(title="Picture service")
    artist = Artist(store, backend, faults, idle_s)
    app.state.artist = artist
    artist.start()

    @app.get("/v1/about")
    def about():
        return {"backend": backend.name, "device": getattr(backend, "device", ""), "accepts_keys": store.use_keys,
                "price_cents": store.price_cents, "money": "simulated", "faults": faults.label if faults else ""}

    @app.post("/v1/pictures", status_code=202)
    async def submit(picture: PictureIn, x_request_key: str | None = Header(default=None)):
        fault = faults.strike("submit", x_request_key or "")
        kind = fault["kind"] if fault else None
        if kind == "rate_limit":
            return JSONResponse({"detail": "too many requests"}, 429, {"Retry-After": str(fault.get("retry_after", fault.get("retry_after_s", 2)))})
        if kind == "lost_request":
            await asyncio.sleep(fault["delay_s"])
            return JSONResponse({"detail": "gave up"}, 503)
        picture_id, _ = store.accept(x_request_key, picture.model_dump())
        artist.wake.set()
        if kind == "lost_reply":
            await asyncio.sleep(fault["delay_s"])
        if kind == "broken_reply":
            return HTMLResponse("<html><body>Something is wrong here</body></html>", 200)
        return {"id": picture_id}

    def shape(row):
        progress = 1.0 if row["state"] == "finished" else artist.progress.get(row["id"], 0.0)
        cost = store.price_cents if row["state"] == "finished" else 0
        return {"id": row["id"], "state": row["state"], "progress": round(progress, 2), "cost_cents": cost,
                "draw_s": row["draw_s"], "error": row["error"]}

    @app.get("/v1/pictures/{picture_id}")
    async def query(picture_id: str):
        fault = faults.strike("status", picture_id)
        if fault:
            await asyncio.sleep(fault["delay_s"])
        row = store.get(picture_id)
        if row is None:
            raise HTTPException(404, "no such picture")
        return shape(row)

    @app.get("/v1/pictures")
    def lookup(key: str):
        return {"pictures": [shape(r) for r in store.find(key)]}

    @app.get("/v1/pictures/{picture_id}/file")
    def fetch(picture_id: str):
        row = store.get(picture_id)
        if row is None or row["state"] != "finished":
            raise HTTPException(404, "not finished")
        return FileResponse(store.folder / row["file"], media_type="image/png")

    @app.post("/v1/free-memory")
    def free_memory():
        if store.busy():
            raise HTTPException(409, "a picture is being drawn")
        artist.free_memory()
        return {"ok": True}

    @app.get("/v1/bill")
    def bill():
        return {"money": "simulated", "charges": store.bill(), "faults": store.faults(), "submits": store.submits()}

    return app


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--backend", choices=["stand-in", "local-image-model"], default="stand-in")
    p.add_argument("--device", default="built-in-graphics")
    p.add_argument("--port", type=int, default=8101)
    p.add_argument("--folder", type=Path, default=Path("work/picture_service"))
    p.add_argument("--faults", default="", help="a fault plan, see faults.py")
    p.add_argument("--price-cents", type=int, default=4, help="simulated price of one picture")
    p.add_argument("--no-keys", action="store_true", help="act like a service that ignores request keys")
    p.add_argument("--stand-in-seconds", type=float, default=0.15)
    p.add_argument("--idle-s", type=float, default=60, help="let go of the model after this many idle seconds")
    a = p.parse_args()
    store = Store(a.folder, a.price_cents, not a.no_keys)
    app = create_app(store, make(a.backend, a.device, a.stand_in_seconds), FaultPlan(store, a.faults), a.idle_s)
    uvicorn.run(app, host="127.0.0.1", port=a.port, log_level="warning")


if __name__ == "__main__":
    main()
