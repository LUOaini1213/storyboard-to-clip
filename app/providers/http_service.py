"""Talks to the picture service that runs as its own program on this computer."""
from __future__ import annotations

import httpx

from .base import UNREADABLE, Busy, NoAnswer, NotSent, PictureRequest, Refused, Status, Unsure, seconds_to_wait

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
        reply = self._get("/v1/about")
        self.accepts_keys, self.price_cents, self.backend = self._read(reply, lambda d: (d["accepts_keys"], d["price_cents"], d["backend"]))
        return reply.json()

    def _get(self, path, **params):
        try:
            reply = self.client.get(path, params=params)
        except httpx.HTTPError as e:
            raise NoAnswer(type(e).__name__) from e
        if reply.status_code >= 500 or reply.status_code == 429:
            raise NoAnswer(f"HTTP {reply.status_code}")
        return reply

    def _read(self, reply, pick):
        """Take what is needed out of a reply. One that cannot be read counts as no answer."""
        try:
            return pick(reply.json())
        except UNREADABLE as e:
            raise NoAnswer("the reply could not be read") from e

    def submit(self, request: PictureRequest, key: str) -> str:
        try:
            reply = self.client.post("/v1/pictures", json=request.as_dict(), headers={"X-Request-Key": key})
        except NEVER_LEFT as e:
            raise NotSent(type(e).__name__) from e
        except httpx.HTTPError as e:
            raise Unsure(type(e).__name__) from e
        if reply.status_code == 429:
            raise Busy(seconds_to_wait(reply.headers.get("Retry-After", "")))
        if reply.status_code >= 500:
            raise Unsure(f"HTTP {reply.status_code}")
        try:
            body = reply.json()
            if reply.status_code < 400:
                return body["id"]
            reason = str(body.get("detail", f"HTTP {reply.status_code}"))
        except UNREADABLE as e:  # for example an error page from a program in between
            raise Unsure("the reply could not be read") from e
        raise Refused(reason)

    def query(self, provider_id: str) -> Status:
        reply = self._get(f"/v1/pictures/{provider_id}")
        if reply.status_code == 404:
            return Status("unknown")
        return self._read(reply, lambda d: Status(d["state"], d["progress"], d["cost_cents"], d["draw_s"], d["error"]))

    def fetch(self, provider_id: str) -> bytes:
        reply = self._get(f"/v1/pictures/{provider_id}/file")
        if reply.status_code != 200:
            raise NoAnswer(f"HTTP {reply.status_code}")
        return reply.content

    def lookup(self, key: str) -> str | None:
        return self._read(self._get("/v1/pictures", key=key), lambda d: d["pictures"][0]["id"] if d["pictures"] else None)

    def free_memory(self) -> None:
        try:
            self.client.post("/v1/free-memory", timeout=60)
        except httpx.HTTPError:
            pass  # the service is not running, so it holds no memory
