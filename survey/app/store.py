"""Postgres storage. One table of answers (the day, never the time) and one of spent challenges."""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import NamedTuple, Protocol

from psycopg_pool import AsyncConnectionPool

from app.migrate import MIGRATIONS, apply
from app.schema import Submission

__all__ = ["MIGRATIONS", "Insert", "PostgresStore", "Store", "today"]
CAP_LOCK = 7_302_025  # advisory lock key: serialises the count-then-insert of the daily cap

INSERT = """
INSERT INTO survey_responses
  (day, source, version, interface, uses_other_interface, uses_scheduler,
   features, liked_most, missed_most, hurdles, other,
   install_tier, music_generation, cpu_cores, gpu, ram, runs_on)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
"""


class Insert(NamedTuple):
    """What an insert did: the UTC day it counted against (days since 1970-01-01), and whether the
    answer was stored. The day is read once the insert holds the lock, so a request that waited
    past midnight reports the day it was really counted in."""

    day: int
    stored: bool


class Store(Protocol):
    async def init(self) -> None: ...

    async def close(self) -> None: ...

    async def first_use(self, sig_hash: bytes, expires_at: datetime) -> bool:
        """Record a challenge as spent; False when it already was."""
        ...

    async def prune_used(self) -> None:
        """Delete the spent challenges that have expired."""
        ...

    async def insert(self, sub: Submission, daily_cap: int) -> Insert:
        """Store the answer, unless the cap of the day it counts against is reached."""
        ...


def today() -> date:
    """The submission day in UTC. Deliberately no time of day."""
    return datetime.now(UTC).date()


def next_whole_hour(moment: datetime) -> datetime:
    """The first hour boundary at or after `moment`.

    Spent challenges are stored with this, not with their exact expiry: the exact one is the issue
    time to the second plus a fixed lifetime, which would let someone with the database tell when
    a visitor opened the page. A later expiry only keeps the row a little longer; the proof is
    refused on its own signed expiry, which the row never feeds.
    """
    floor = moment.replace(minute=0, second=0, microsecond=0)
    return floor if floor == moment else floor + timedelta(hours=1)


class PostgresStore:
    def __init__(
        self,
        dsn: str,
        pool_max: int = 4,
        pool_timeout_s: float = 3.0,
        migrate: bool = True,
        migrate_dsn: str = "",
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._clock = clock
        self._dsn = dsn
        self._migrate = migrate
        self._migrate_dsn = migrate_dsn or dsn
        # A few reused connections, and a bounded wait for one: a flood queues briefly then
        # gets "resting" instead of opening a Postgres connection per request.
        self._pool = AsyncConnectionPool(
            dsn, min_size=1, max_size=pool_max, timeout=pool_timeout_s, open=False
        )

    async def init(self) -> None:
        if self._migrate:  # off when a separate job migrates and this role cannot
            await apply(self._migrate_dsn)
        await self._pool.open()
        await self.prune_used()

    async def close(self) -> None:
        await self._pool.close()

    async def first_use(self, sig_hash: bytes, expires_at: datetime) -> bool:
        async with self._pool.connection() as conn:
            cur = await conn.execute(
                "INSERT INTO used_challenges (sig_hash, expires_on) VALUES (%s, %s) "
                "ON CONFLICT DO NOTHING",
                (sig_hash, next_whole_hour(expires_at)),
            )
            return cur.rowcount == 1

    async def prune_used(self) -> None:
        async with self._pool.connection() as conn:
            # A function, so the service's role needs no DELETE right on the table.
            await conn.execute("SELECT prune_used_challenges()")

    async def insert(self, sub: Submission, daily_cap: int) -> Insert:
        async with self._pool.connection() as conn:
            # One writer at a time past this point, so the count below cannot go stale.
            await conn.execute("SELECT pg_advisory_xact_lock(%s)", (CAP_LOCK,))
            # The day is read after the pool wait and the lock, which can both span midnight.
            day = datetime.fromtimestamp(self._clock(), UTC).date()
            cur = await conn.execute("SELECT count(*) FROM survey_responses WHERE day = %s", (day,))
            (stored,) = await cur.fetchone()  # type: ignore[misc]
            epoch_day = (day - date(1970, 1, 1)).days
            if stored >= daily_cap:
                return Insert(epoch_day, False)
            await conn.execute(INSERT, (day, *self._values(sub)))
            return Insert(epoch_day, True)

    @staticmethod
    def _values(sub: Submission) -> tuple:
        return (
            sub.source, sub.version, sub.interface, sub.uses_other_interface,
            sub.uses_scheduler, sub.features, sub.liked_most, sub.missed_most,
            sub.hurdles, sub.other, sub.install_tier, sub.music_generation, sub.cpu_cores,
            sub.gpu, sub.ram, sub.runs_on,
        )  # fmt: skip
