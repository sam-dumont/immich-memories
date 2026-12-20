from __future__ import annotations

import os
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime

import altcha
import httpx
import pytest
from app.config import Settings
from app.main import create_app
from app.schema import Submission
from app.store import Insert

TEST_DSN = os.environ.get("SURVEY_TEST_DATABASE_URL", "")
NEEDS_DB = pytest.mark.skipif(
    not TEST_DSN, reason="SURVEY_TEST_DATABASE_URL not set: Postgres-backed tests skipped"
)

KEY_FOR_PROCESSES = TEST_KEY = (
    "75fd3b07d127931f7b5a4b1e415c9526608e69fce6702e1a05f8b3d07b00b766"  # random, test only
)

BASE = Settings(
    database_url=TEST_DSN,
    altcha_hmac_key=TEST_KEY,
    altcha_cost=100,
    submit_burst=50,
    challenge_burst=50,
)


@pytest.fixture(autouse=True)
def restore_logging():
    """uvicorn.Config applies the service's log config globally; undo it after each test."""
    import logging

    names = ("survey", "uvicorn", "uvicorn.error", "uvicorn.access")
    saved = {
        n: (list(lg.handlers), lg.propagate, lg.level, lg.disabled)
        for n in names
        for lg in [logging.getLogger(n)]
    }
    yield
    for name, (handlers, propagate, level, disabled) in saved.items():
        lg = logging.getLogger(name)
        lg.handlers, lg.propagate, lg.level, lg.disabled = handlers, propagate, level, disabled


class Clock:
    def __init__(self) -> None:
        self.now = time.time()

    def __call__(self) -> float:
        return self.now


class MemoryStore:
    def __init__(self) -> None:
        self.rows: list[Submission] = []
        self.clock: Callable[[], float] = time.time
        self.used: set[bytes] = set()

    async def init(self) -> None:
        pass

    async def close(self) -> None:
        pass

    async def first_use(self, sig_hash: bytes, expires_at: datetime) -> bool:
        if sig_hash in self.used:
            return False
        self.used.add(sig_hash)
        return True

    async def prune_used(self) -> None:
        self.pruned = getattr(self, "pruned", 0) + 1

    async def insert(self, sub: Submission, daily_cap: int) -> Insert:
        day = int(self.clock() // 86_400)
        if len(self.rows) >= daily_cap:
            return Insert(day, False)
        self.rows.append(sub)
        return Insert(day, True)


class Env:
    def __init__(self, settings: Settings, store=None, peer: str = "198.51.100.23") -> None:
        self.clock = Clock()
        self.store = store or MemoryStore()
        if isinstance(self.store, MemoryStore):
            self.store.clock = self.clock
        self.app = create_app(settings, self.store, self.clock)
        self.http = self.client(peer)

    def client(self, peer: str) -> httpx.AsyncClient:
        """A client whose requests arrive from `peer`, as the socket would report it."""
        transport = httpx.ASGITransport(
            app=self.app, client=(peer, 5000), raise_app_exceptions=False
        )
        return httpx.AsyncClient(transport=transport, base_url="http://survey.test")

    async def solved(self) -> str:
        data = (await self.http.get("/api/challenge")).json()
        challenge = altcha.Challenge.from_dict(data)
        solution = altcha.solve_challenge(challenge)
        return altcha.Payload(challenge, solution).to_base64()

    async def submit(self, altcha_payload: str | None = None, wait: float = 9.0, http=None, **over):
        payload = altcha_payload if altcha_payload is not None else await self.solved()
        self.clock.now += wait
        body = {**valid_body(), **over, "altcha": payload}
        return await (http or self.http).post("/api/responses", json=body)


def valid_body() -> dict:
    return {
        "source": "app",
        "version": "1.1.2",
        "interface": "gui",
        "uses_other_interface": True,
        "uses_scheduler": "yes",
        "features": ["period", "people"],
        "install_tier": "gpu",
        "music_generation": "yes",
        "cpu_cores": "9_16",
        "gpu": "nvidia",
        "ram": "17_32",
        "runs_on": "docker",
        "liked_most": "The titles.",
        "missed_most": "",
        "hurdles": "",
        "other": "",
        "website": "",
    }


@pytest.fixture
def env():
    return Env(BASE)


@pytest.fixture
def tight_env():
    return Env(replace(BASE, submit_burst=2, submit_per_minute=0.01))
