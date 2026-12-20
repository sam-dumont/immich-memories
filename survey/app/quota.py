"""Daily quota of stored rows per network block, in memory only.

The global daily cap bounds cost, but a few dozen networks could fill it with junk. This spreads
the cap: one IPv6 /48 or IPv4 /24 may have at most N rows stored per UTC day, and one IPv6 /32
(65,536 /48s) at most ten times that. The counts are keyed
by a salted hash of the block, live in this process only, and are dropped at UTC midnight; nothing
here is written to disk or a log. At most the daily cap's worth of keys can ever exist.
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Callable

from app.ratelimit import block_of, v6_32_of

SECONDS_PER_DAY = 86_400


class DailyQuota:
    def __init__(
        self, per_block: int, clock: Callable[[], float], per_v6_32: int | None = None
    ) -> None:
        self._limit = per_block
        self._limit_32 = 10 * per_block if per_v6_32 is None else per_v6_32
        self._clock = clock
        self._salt = os.urandom(16)
        self._day = self._today()
        self._used: dict[bytes, int] = {}

    def _today(self) -> int:
        return int(self._clock() // SECONDS_PER_DAY)

    def _rollover(self) -> None:
        if (today := self._today()) != self._day:
            self._day, self._used = today, {}

    def sweep(self) -> None:
        """Forget yesterday's counts now, with no request needed to trigger it."""
        self._rollover()

    def entries(self) -> int:
        return len(self._used)

    def _keys(self, client: str) -> list[tuple[bytes, int]]:
        """(salted key, limit) for the client's /48 or /24 and, on IPv6, its /32."""
        self._rollover()
        blocks = [(block_of(client), self._limit)]
        if (wide := v6_32_of(client)) is not None:
            blocks.append((f"v6/32 {wide}", self._limit_32))
        return [
            (hashlib.blake2b(name.encode(), key=self._salt, digest_size=16).digest(), limit)
            for name, limit in blocks
        ]

    def has_room(self, client: str) -> bool:
        """Cheap early look; reserve() is the binding check."""
        return all(self._used.get(key, 0) < limit for key, limit in self._keys(client))

    def reserve(self, client: str) -> bool:
        """Count one stored row against the blocks, or refuse when either quota is spent."""
        keys = self._keys(client)
        if not all(self._used.get(key, 0) < limit for key, limit in keys):
            return False
        for key, _ in keys:
            self._used[key] = self._used.get(key, 0) + 1
        return True

    def release(self, client: str) -> None:
        """Give a reservation back when the row was not stored after all."""
        for key, _ in self._keys(client):
            if self._used.get(key, 0) > 0:
                self._used[key] -= 1
