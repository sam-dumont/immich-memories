"""A fake Immich that goes away and comes back, on a clock no test has to wait for."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable
from functools import partial

import httpx

from immich_memories.api import outage
from tests.immich_fakes import ImmichWire

MINUTE = 60.0


class OutageClock:
    """Seconds that pass only when something sleeps."""

    def __init__(self) -> None:
        self.now = 0.0
        self._lock = threading.Lock()

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        with self._lock:
            self.now += seconds
        await _really_sleep(0)


_really_sleep = asyncio.sleep


class RestartingImmich:
    """Serves originals; away between two moments, or for good."""

    def __init__(
        self,
        clock: OutageClock,
        *,
        away: tuple[float, float] | None = None,
        refuses: bool = True,
        bad: dict[str, int] | None = None,
        content: Callable[[str], bytes] = lambda _asset_id: b"original",
    ) -> None:
        self.clock, self.away, self.refuses = clock, away, refuses
        self.bad, self.content = bad or {}, content
        self.checks: list[float] = []
        self.served: list[str] = []
        self.wire = ImmichWire(self._answer)

    @property
    def is_away(self) -> bool:
        return self.away is not None and self.away[0] <= self.clock.now < self.away[1]

    def _answer(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/users/me":
            self.checks.append(self.clock.now)
        if self.is_away:
            if self.refuses:
                raise httpx.ConnectError("Connection refused", request=request)
            return httpx.Response(503)
        if path == "/api/users/me":
            return httpx.Response(200, json={})
        parts = path.split("/")
        asset_id = parts[3] if len(parts) > 3 else ""
        if asset_id in self.bad:
            return httpx.Response(self.bad[asset_id])
        self.served.append(asset_id)
        return httpx.Response(200, content=self.content(asset_id))


def use(monkeypatch, immich: RestartingImmich) -> None:
    """Every client this test opens talks to ``immich``, and every wait passes on its clock."""
    # WHY: the network and the wall clock are external; clients, retries and waits are real.
    monkeypatch.setattr(
        httpx, "AsyncClient", partial(httpx.AsyncClient, transport=immich.wire.transport)
    )
    monkeypatch.setattr(asyncio, "sleep", immich.clock.sleep)
    monkeypatch.setattr(outage, "run_clock", immich.clock)
