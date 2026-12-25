"""An adapter for a paid picture service on the internet that answers in one single call.

NOT CONNECTED TO THE APP, AND NEVER RUN AGAINST A REAL SERVICE. The tests use a pretend service.
Before a real one is used, the word "simulated" has to go from the page, because the money would be real.

Such a service often has no job number to ask for later and does not know request keys. So:
  * submit() makes the whole call and stores the picture on disk under the request key;
  * query() and fetch() only read that file;
  * accepts_keys is False, so after silence the engine asks a person and does not send again.
"""
from __future__ import annotations

import base64
import os
from pathlib import Path

import httpx

from .base import UNREADABLE, Busy, NoAnswer, NotSent, PictureRequest, Refused, Status, Unsure, seconds_to_wait
from .http_service import NEVER_LEFT


class CloudPictures:
    accepts_keys = False

    def __init__(self, url: str, model: str, api_key: str, price_cents: int, spool: Path, timeout_s: float = 120):
        if not api_key:
            raise ValueError("no key for the cloud service was given")
        self.name, self.url, self.model, self.price_cents = f"cloud: {model}", url, model, price_cents
        self.spool = Path(spool)
        self.spool.mkdir(parents=True, exist_ok=True)
        self.client = httpx.Client(timeout=httpx.Timeout(timeout_s, connect=5), headers={"Authorization": f"Bearer {api_key}"})

    def about(self):
        return {"backend": self.name, "accepts_keys": False, "price_cents": self.price_cents, "faults": ""}

    def submit(self, request: PictureRequest, key: str) -> str:
        body = {"model": self.model, "prompt": request.prompt, "size": f"{request.width}x{request.height}",
                "seed": request.seed, "n": 1}
        try:
            reply = self.client.post(self.url, json=body)
        except NEVER_LEFT as e:
            raise NotSent(type(e).__name__) from e
        except httpx.HTTPError as e:
            raise Unsure(type(e).__name__) from e
        if reply.status_code == 429:
            raise Busy(seconds_to_wait(reply.headers.get("Retry-After", "")))
        if reply.status_code >= 500:
            raise Unsure(f"HTTP {reply.status_code}")
        if reply.status_code >= 400:
            raise Refused(f"HTTP {reply.status_code}")
        try:
            item = reply.json()["data"][0]
            data = base64.b64decode(item["b64_json"]) if "b64_json" in item else self._download(item["url"])
        except (*UNREADABLE, httpx.HTTPError) as e:
            raise Unsure(f"the reply could not be read ({type(e).__name__})") from e
        part = self.spool / f"{key}.part"
        part.write_bytes(data)
        os.replace(part, self.spool / f"{key}.png")
        return key

    def _download(self, url):
        reply = httpx.get(url, timeout=60)  # without the key: the file may live on another host
        reply.raise_for_status()
        return reply.content

    def query(self, provider_id: str) -> Status:
        if (self.spool / f"{provider_id}.png").exists():
            return Status("finished", 1.0, self.price_cents)
        return Status("unknown")

    def fetch(self, provider_id: str) -> bytes:
        try:
            return (self.spool / f"{provider_id}.png").read_bytes()
        except OSError as e:
            raise NoAnswer("the stored picture is gone") from e

    def lookup(self, key: str) -> str | None:
        """Only knows pictures that reached this computer."""
        return key if (self.spool / f"{key}.png").exists() else None

    def free_memory(self) -> None:
        pass
