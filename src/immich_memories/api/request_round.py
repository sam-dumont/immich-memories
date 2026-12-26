"""One round of an Immich request: the attempts its own backoff allows, and how they ended."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any


@dataclass
class RequestRound:
    """One round of a request: its backoff, and the answer or the error it ended on."""

    delays: tuple[float, ...]
    before_retry: Callable[[], Awaitable[Any]] | None
    answer: Any = None
    error: Exception | None = None
    answered: bool = False
    transient: bool = True
    # The connection itself failed, so nothing reached Immich.
    unsent: bool = False

    @property
    def refused(self) -> bool:
        """Whether Immich answered, with a status that says "not now"."""
        return getattr(self.error, "status_code", None) is not None

    async def settled_already(self) -> bool:
        """Whether an earlier attempt landed after all; its result is then the answer."""
        if self.before_retry is not None and (settled := await self.before_retry()) is not None:
            self.answer, self.answered = settled, True
        return self.answered
