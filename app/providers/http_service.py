"""Talks to the picture service that runs as its own program on this computer."""
from __future__ import annotations

import httpx

from .base import Busy, NoAnswer, NotSent, PictureRequest, Refused, Status, Unsure

NEVER_LEFT = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)


class HttpPictureService:
    name = "picture service on this computer"

    def __init__(self, url: str, reply_timeout_s: float = 5.0):
        self.client = httpx.Client(base_url=url, trust_env=False,
                                   timeout=httpx.Timeout(reply_timeout_s, connect=2.0))
        self.accepts_keys = True
        self.price_cents = 4
        self.backend = "unknown"

    def about(self) -> dict:
        """Read the price and the abilities of the service. Raises NoAnswer if it is not running."""
        info = self._get("/v1/about").json()
        self.accepts_keys = info["accepts_keys"]
        self.price_cents = info["price_cents"]
        self.backend = info["backend"]
        return info

    def _get(self, path, **params):
        try:
            reply = self.client.get(path, params=params)
        except httpx.HTTPError as e:
            raise NoAnswer(type(e).__name__) from e
        if reply.status_code >= 500 or reply.status_code == 429:
            raise NoAnswer(f"HTTP {reply.status_code}")
        return reply

    def submit(self, request: PictureRequest, key: str) -> str:
        try:
            reply = self.client.post("/v1/pictures", json=request.as_dict(), headers={"X-Request-Key": key})
        except NEVER_LEFT as e:
            raise NotSent(type(e).__name__) from e
        except httpx.HTTPError as e:
            raise Unsure(type(e).__name__) from e
        if reply.status_code == 429:
            raise Busy(float(reply.headers.get("Retry-After", 0)))
        if reply.status_code >= 500:
            raise Unsure(f"HTTP {reply.status_code}")
        if reply.status_code >= 400:
            raise Refused(str(reply.json().get("detail", f"HTTP {reply.status_code}")))
        return reply.json()["id"]

    def query(self, provider_id: str) -> Status:
        reply = self._get(f"/v1/pictures/{provider_id}")
        if reply.status_code == 404:
            return Status("unknown")
        d = reply.json()
        return Status(d["state"], d["progress"], d["cost_cents"], d["draw_s"], d["error"])

    def fetch(self, provider_id: str) -> bytes:
        reply = self._get(f"/v1/pictures/{provider_id}/file")
        if reply.status_code != 200:
            raise NoAnswer(f"HTTP {reply.status_code}")
        return reply.content

    def lookup(self, key: str) -> str | None:
        found = self._get("/v1/pictures", key=key).json()["pictures"]
        return found[0]["id"] if found else None

    def free_memory(self) -> None:
        try:
            self.client.post("/v1/free-memory", timeout=60)
        except httpx.HTTPError:
            pass  # the service is not running, so it holds no memory
