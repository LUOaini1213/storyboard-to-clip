"""Settings, read once from environment variables. Every amount of money here is simulated."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _env(name, default, kind=str):
    value = os.environ.get("S2C_" + name)
    return default if value is None else kind(value)


@dataclass
class Settings:
    work_dir: Path = field(default_factory=lambda: Path(_env("WORK_DIR", str(ROOT / "work"))))
    picture_url: str = field(default_factory=lambda: _env("PICTURE_URL", "http://127.0.0.1:8101"))
    ollama_url: str = field(default_factory=lambda: _env("OLLAMA_URL", "http://127.0.0.1:11434"))
    llm_model: str = field(default_factory=lambda: _env("LLM_MODEL", "qwen3.5:4b"))
    # 0 keeps the language model on the processor; empty lets Ollama decide.
    llm_num_gpu: str = field(default_factory=lambda: _env("LLM_NUM_GPU", ""))
    writer: str = field(default_factory=lambda: _env("WRITER", "auto"))  # auto, model or template

    width: int = field(default_factory=lambda: _env("WIDTH", 640, int))
    height: int = field(default_factory=lambda: _env("HEIGHT", 384, int))
    steps: int = field(default_factory=lambda: _env("STEPS", 4, int))

    default_cap_cents: int = field(default_factory=lambda: _env("CAP_CENTS", 20, int))
    highest_cap_cents: int = field(default_factory=lambda: _env("HIGHEST_CAP_CENTS", 500, int))
    max_in_flight: int = field(default_factory=lambda: _env("MAX_IN_FLIGHT", 2, int))
    max_tries: int = field(default_factory=lambda: _env("MAX_TRIES", 6, int))
    backoff_first_s: float = field(default_factory=lambda: _env("BACKOFF_FIRST_S", 2.0, float))
    backoff_most_s: float = field(default_factory=lambda: _env("BACKOFF_MOST_S", 60.0, float))
    poll_s: float = field(default_factory=lambda: _env("POLL_S", 0.5, float))
    reply_timeout_s: float = field(default_factory=lambda: _env("REPLY_TIMEOUT_S", 5.0, float))
    slow_job_s: float = field(default_factory=lambda: _env("SLOW_JOB_S", 1800.0, float))
    # Before a "was it accepted?" lookup, wait this long, so that a late request can still arrive.
    settle_s: float = field(default_factory=lambda: _env("SETTLE_S", 5.0, float))

    clip_width: int = field(default_factory=lambda: _env("CLIP_WIDTH", 960, int))
    faults_file: str = field(default_factory=lambda: _env("FAULTS", ""))
    pause_at: str = field(default_factory=lambda: _env("PAUSE_AT", ""))

    @property
    def db_path(self) -> Path:
        return self.work_dir / "app.db"

    @property
    def files_dir(self) -> Path:
        return self.work_dir / "files"
