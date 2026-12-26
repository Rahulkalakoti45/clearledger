"""Runtime configuration, read from the environment (see .env.example)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from clearledger.memory.base import MemoryStore, NullMemory

MIN_ACCESS_CODE = 12


@dataclass(frozen=True)
class Settings:
    memory_backend: str  # hindsight | local | none
    hindsight_url: str
    hindsight_api_key: str | None = field(repr=False)  # keys never reach a log
    bank_id: str
    groq_api_key: str | None = field(repr=False)
    groq_model: str
    groq_base_url: str
    seed: int
    band_api_key: str | None = field(default=None, repr=False)
    band_url: str = "https://app.band.ai/api/v1/agent"
    band_chat_id: str | None = None
    band_human_id: str | None = None
    access_code: str | None = field(default=None, repr=False)
    users_file: Path | None = None  # personal sign-in, if set
    own_data: bool = False  # may company data be loaded without sign-in? Never on a shared site

    def __post_init__(self) -> None:
        # Guessing is not slowed down (that would let a stranger lock everyone out), so the
        # code itself has to be too long to guess.
        if self.access_code and len(self.access_code) < MIN_ACCESS_CODE:
            raise ValueError(f"CLEARLEDGER_ACCESS_CODE needs at least {MIN_ACCESS_CODE} characters")

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            memory_backend=os.getenv("CLEARLEDGER_MEMORY", "hindsight"),
            hindsight_url=os.getenv("HINDSIGHT_URL", "http://localhost:8888"),
            hindsight_api_key=os.getenv("HINDSIGHT_API_KEY") or None,
            bank_id=os.getenv("CLEARLEDGER_BANK", "clearledger-ap"),
            groq_api_key=os.getenv("GROQ_API_KEY") or None,
            groq_model=os.getenv("GROQ_MODEL", "openai/gpt-oss-120b"),
            groq_base_url=os.getenv("GROQ_BASE_URL", "https://api.groq.com/openai/v1"),
            seed=int(os.getenv("CLEARLEDGER_SEED", "7")),
            band_api_key=os.getenv("BAND_API_KEY") or None,
            band_url=os.getenv("BAND_API_URL", "https://app.band.ai/api/v1/agent"),
            band_chat_id=os.getenv("BAND_CHAT_ID") or None,
            band_human_id=os.getenv("BAND_HUMAN_ID") or None,
            access_code=os.getenv("CLEARLEDGER_ACCESS_CODE") or None,
            users_file=Path(users) if (users := os.getenv("CLEARLEDGER_USERS")) else None,
            own_data=os.getenv("CLEARLEDGER_OWN_DATA", "").lower() in ("1", "true", "yes", "on"),
        )


def build_memory(settings: Settings, backend: str | None = None) -> MemoryStore:
    backend = backend or settings.memory_backend
    if backend == "hindsight":
        from clearledger.memory.hindsight_store import HindsightMemory

        return HindsightMemory.connect(
            settings.hindsight_url, settings.hindsight_api_key, settings.bank_id
        )
    if backend == "local":
        from clearledger.memory.local_store import LocalMemory

        return LocalMemory()
    if backend == "none":
        return NullMemory()
    raise ValueError(f"unknown memory backend {backend!r} (use hindsight, local or none)")
