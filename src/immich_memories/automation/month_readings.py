"""One month's readings for the library fill, and what came of them.

A month can come to nothing for good reasons: the gate refused its pictures, or the model
answered and no answer could be used. Neither says the text model is down. Only its requests
do, so they are watched here: down means every request of the month got no answer.
"""

from __future__ import annotations

import calendar
from collections.abc import Callable, Iterator, Mapping, Sequence
from datetime import date
from enum import StrEnum
from typing import TYPE_CHECKING, Any

import httpx

from immich_memories.timeperiod import DateRange, custom_range

if TYPE_CHECKING:
    from immich_memories.analysis.judgments.text_gateway import SyncTextPromptRequester
    from immich_memories.config.loader import Config

# What an endpoint answers about the request it was sent (malformed, too long), not about itself.
_ABOUT_THE_REQUEST = frozenset({400, 413, 422})


class MonthReading(StrEnum):
    """What came of one month's readings."""

    BANKED = "banked"
    # Nothing to read, or every answer was refused: the store remembers it, no request is owed.
    SETTLED = "settled"
    # Some requests failed while others were answered: the next run asks again.
    LATER = "later"
    # Not one request got an answer.
    DOWN = "down"


def month_window(month: str) -> DateRange:
    """The calendar month `YYYY-MM` names, first day to last."""
    year, number = (int(part) for part in month.split("-"))
    return custom_range(
        date(year, number, 1), date(year, number, calendar.monthrange(year, number)[1])
    )


def _got_no_answer(error: Exception) -> bool:
    """A connection, a timeout or an HTTP error, unless it is an answer about this request."""
    if isinstance(error, httpx.HTTPStatusError):
        return error.response.status_code not in _ABOUT_THE_REQUEST
    return isinstance(error, (httpx.TransportError, TimeoutError))


class _WatchedRequester:
    """The text model's requester, keeping whether any request was answered.

    It forwards the episode reader's and the account writer's requests and writes no prompt.
    """

    def __init__(self, inner: SyncTextPromptRequester) -> None:
        self._inner = inner
        self.answered = False
        self.failed = False
        self._unreached = False

    @property
    def down(self) -> bool:
        return self._unreached and not self.answered

    def _watch(self, ask: Callable[..., str], *args: Any, **options: Any) -> str:
        try:
            answer = ask(*args, **options)
        except Exception as error:
            self.failed = True
            if _got_no_answer(error):
                self._unreached = True
            else:
                self.answered = True
            raise
        self.answered = True
        return answer

    def __call__(self, prompt: str) -> str:
        return self._watch(self._inner, prompt)

    def request_with_budget(
        self, prompt: str, *, max_tokens: int, response_format: Mapping[str, Any] | None = None
    ) -> str:
        return self._watch(
            self._inner.request_with_budget,
            prompt,
            max_tokens=max_tokens,
            response_format=response_format,
        )

    def iter_independent(
        self, work: Callable[[Any, Any], Any], items: Sequence[Any]
    ) -> Iterator[tuple[Any, Any]]:
        yield from self._inner.iter_independent(lambda _inner, item: work(self, item), items)


def bank_month_readings(
    client, config: Config, month: str, left_out: Mapping[str, str]
) -> MonthReading:
    """Bank one month's episode readings and account, as `prepare --overviews` does.

    `left_out` names the pictures that can't be read, with the reason: the month is read
    without them, and the store remembers it so the fill reads it again once they can be.
    """
    from immich_memories.analysis.preparation.scope import eligible_source
    from immich_memories.analysis.runtime.period_accounts import (
        catalogue_prepared_window,
        catalogue_requester,
    )
    from immich_memories.analysis.sources.album_index import ALBUM_MEMBERS_NAME, RunAlbumNames
    from immich_memories.automation.month_omissions import MonthOmissions
    from immich_memories.db import open_store

    scope, sources, assets = eligible_source(client, config, [month_window(month)])
    if not assets:
        return MonthReading.SETTLED
    asked = _WatchedRequester(catalogue_requester(config))
    try:
        catalogue, _unread = catalogue_prepared_window(
            sources,
            scope=scope,
            config=config,
            unservable=left_out,
            albums=RunAlbumNames(client, memo_path=config.cache.cache_path / ALBUM_MEMBERS_NAME),
            requester=asked,
            client=client,
        )
    except Exception:
        if asked.down:
            return MonthReading.DOWN
        raise
    if asked.down:
        return MonthReading.DOWN
    if not catalogue.months and asked.failed:
        return MonthReading.LATER
    account = catalogue.months.get(month)
    MonthOmissions(open_store(config)).settle(
        month, account=account.key if account else None, left_out=left_out
    )
    return MonthReading.BANKED if catalogue.months else MonthReading.SETTLED
