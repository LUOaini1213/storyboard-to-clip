"""The one interface every picture maker has: submit, query, fetch.

The errors matter as much as the calls. The engine must know one thing after every failed
submit: could the other side have accepted the request, and so charge for it?

    NotSent   no   the request never left, try again freely
    Busy      no   refused because of a rate limit, wait and try again
    Refused   no   refused for good, for example because of the text
    Unsure    MAYBE  no answer, or a broken one; sending a new request could buy a second picture
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Protocol


@dataclass(frozen=True)
class PictureRequest:
    prompt: str
    width: int
    height: int
    steps: int
    seed: int

    def as_dict(self):
        return asdict(self)


@dataclass(frozen=True)
class Status:
    state: str  # waiting, drawing, finished, failed or unknown (the service has no such job)
    progress: float = 0.0
    cost_cents: int = 0
    draw_s: float | None = None
    error: str = ""


class ProviderError(Exception):
    pass


class NotSent(ProviderError):
    pass


class Busy(ProviderError):
    def __init__(self, retry_after_s: float = 0.0):
        super().__init__("too many requests")
        self.retry_after_s = retry_after_s


class Refused(ProviderError):
    pass


class Unsure(ProviderError):
    pass


class NoAnswer(ProviderError):
    """A query or a fetch got no answer. These cost nothing, so they can always be repeated."""


class Provider(Protocol):
    name: str
    accepts_keys: bool  # True: the same key sent twice gives the same job and one charge
    price_cents: int

    def submit(self, request: PictureRequest, key: str) -> str: ...

    def query(self, provider_id: str) -> Status: ...

    def fetch(self, provider_id: str) -> bytes: ...

    def lookup(self, key: str) -> str | None:
        """Find a job by its key. Only used when accepts_keys is True."""

    def free_memory(self) -> None:
        """Let go of a loaded model, if there is one on this computer."""
