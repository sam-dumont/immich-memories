"""Keep preparing the library after the nightly film, newest pictures first, until a deadline.

A film prepares only the pictures it reaches (fill on demand). Everything else waits until a film
or a request asks, and then that request waits for it. The daily run has hours left once its film
is done, so it spends them here: the same preparation `prepare` and `--ask` pay for (captions,
model facts, face reads, each month's readings), over the pictures nothing has prepared yet,
newest month first and back in time.

There is no cursor. What is left is whatever the store says is unprepared, so a fill stopped at
its deadline starts the next night exactly where it stopped, and a picture a film prepared in
between is simply no longer owed. A film or a request somebody starts wins: the fill checks for
one at every request boundary and ends the night when it sees one. A model service that stops
answering ends the fill with a log line; the film it follows has already been recorded. A month
whose readings cannot be made is logged and skipped, so it never holds back the older ones.
"""

from __future__ import annotations

import calendar
import logging
import traceback
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from enum import StrEnum
from typing import TYPE_CHECKING, Any

import sqlalchemy as sa
from sqlalchemy.exc import SQLAlchemyError

from immich_memories.api.models import Asset, VideoClipInfo
from immich_memories.db import Store, now_db, open_store, upsert
from immich_memories.db.tables.store_meta import store_meta
from immich_memories.operations.cancellation import PipelineCancelled, cancellation_scope
from immich_memories.timeperiod import DateRange, custom_range

if TYPE_CHECKING:
    from immich_memories.analysis.preparation.acquire import PreparationResult
    from immich_memories.automation.models import AutomationAttempt, AutoRunResult
    from immich_memories.automation.runner import AutomationLease
    from immich_memories.config.loader import Config

Source = Asset | VideoClipInfo

logger = logging.getLogger(__name__)

# The `store_meta` key of the last fill's report, which `auto status` shows.
FILL_RECORD = "library_fill"

# Pictures per preparation pass: each pass banks what it finished, so a stop between passes
# costs nothing, and one inside a pass loses at most the picture in flight.
BATCH = 200

# How often the fill asks whether somebody started a film. A lease probe is a lock file or a
# database round trip; the deadline is read at every request boundary.
_PROBE_EVERY = timedelta(seconds=30)


class FillEnd(StrEnum):
    """Why a fill stopped."""

    DONE = "done"
    DEADLINE = "deadline"
    YIELDED = "yielded"
    ENDPOINT = "endpoint unreachable"
    ERROR = "error"


_END_WORDS = {
    FillEnd.DONE: "went through the whole library",
    FillEnd.DEADLINE: "stopped at the deadline",
    FillEnd.YIELDED: "stopped for a film somebody started",
    FillEnd.ENDPOINT: "stopped: a model service did not answer",
    FillEnd.ERROR: "stopped on an error",
}


@dataclass(frozen=True)
class FillReport:
    """What one fill did, and what it left for the next one."""

    started_at: datetime
    finished_at: datetime
    deadline: datetime
    ended: FillEnd
    prepared: int
    # Pictures still owing a fact once the fill stopped; None when it stopped before it had
    # read the whole library.
    remaining: int | None
    readings: int = 0
    readings_remaining: int | None = None
    reached: str | None = None
    # Months whose reading raised: left for the next fill, counted in `readings_remaining` too.
    readings_skipped: int = 0

    def line(self) -> str:
        """One line for a log, `auto run` and `auto status`."""
        left = (
            f"{self.remaining:,} left" if self.remaining is not None else "the rest not counted yet"
        )
        text = f"Library preparation: {self.prepared:,} pictures prepared, {left}"
        if self.readings or self.readings_remaining:
            text += f"; {self.readings:,} month readings banked"
            if self.readings_remaining is not None:
                text += f", {self.readings_remaining:,} to go"
            if self.readings_skipped:
                text += f", {self.readings_skipped:,} skipped on an error"
        text += f" ({_END_WORDS[self.ended]}"
        if self.reached and self.ended is not FillEnd.DONE:
            text += f", back to {self.reached}"
        return text + ")"

    def to_dict(self) -> dict[str, Any]:
        """The stable machine-facing form, stored and served by status."""
        return {
            "started_at": self.started_at.isoformat(),
            "finished_at": self.finished_at.isoformat(),
            "deadline": self.deadline.isoformat(),
            "ended": self.ended.value,
            "prepared": self.prepared,
            "remaining": self.remaining,
            "readings": self.readings,
            "readings_remaining": self.readings_remaining,
            "readings_skipped": self.readings_skipped,
            "reached": self.reached,
        }

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> FillReport:
        return cls(
            started_at=datetime.fromisoformat(value["started_at"]),
            finished_at=datetime.fromisoformat(value["finished_at"]),
            deadline=datetime.fromisoformat(value["deadline"]),
            ended=FillEnd(value["ended"]),
            prepared=int(value["prepared"]),
            remaining=value.get("remaining"),
            readings=int(value.get("readings") or 0),
            readings_remaining=value.get("readings_remaining"),
            readings_skipped=int(value.get("readings_skipped") or 0),
            reached=value.get("reached"),
        )


def remember_fill(store: Store, report: FillReport) -> None:
    """Keep the last fill's report, replacing the one before."""
    with store.begin() as connection:
        upsert(
            connection,
            store_meta,
            [{"key": FILL_RECORD, "value": report.to_dict(), "updated_at": now_db()}],
            ["key"],
        )


def last_fill(store: Store) -> FillReport | None:
    """The last fill's report, or None before the first one."""
    with store.connect() as connection:
        value = connection.execute(
            sa.select(store_meta.c.value).where(store_meta.c.key == FILL_RECORD)
        ).scalar()
    if not isinstance(value, dict):
        return None
    try:
        return FillReport.from_dict(value)
    except (KeyError, TypeError, ValueError):
        return None


def manual_work_running(store: Store, automation_lease_held: Callable[[], bool]) -> bool:
    """Whether somebody started a film or a request: the automation lease, or a live run."""
    from immich_memories.tracking.run_database import RunDatabase
    from immich_memories.tracking.run_observations import current_tracker

    if automation_lease_held():
        return True
    own = current_tracker()
    database = RunDatabase(store)
    return any(
        database.run_lease(run_id).held_elsewhere()
        for run_id in database.running_run_ids()
        if own is None or run_id != own.run_id
    )


class _EndpointDown(Exception):
    """A producer prepared nothing and said why: its service is not answering."""

    def __init__(self, producers: Sequence[str]) -> None:
        super().__init__(", ".join(producers))
        self.producers = tuple(producers)


def _where(error: BaseException) -> str:
    """The error's type and the module and line that raised it, never its text.

    The text can hold config values or what a picture shows. When a library raised it, the
    line of this app that called it is named too.
    """
    frames = [
        (str(frame.f_globals.get("__name__", "?")), line)
        for frame, line in traceback.walk_tb(error.__traceback__)
    ]
    named = type(error).__name__
    if not frames:
        return named
    module, line = frames[-1]
    text = f"{named} at {module}:{line}"
    ours = [frame for frame in frames if frame[0].startswith("immich_memories.")]
    if ours and ours[-1] != frames[-1]:
        text += f" (called from {ours[-1][0]}:{ours[-1][1]})"
    return text


def _ends_every_month(error: Exception) -> bool:
    """Whether the next month would fail the same way: Immich, the store or the provider's
    answer to this account, not something about one month's pictures."""
    from immich_memories.analysis.llm.provider_failure import REFUSED, provider_failure
    from immich_memories.api.access_clients import AccountReadFailed
    from immich_memories.api.immich import ImmichAPIError, ImmichStoppedAnswering

    refusal = provider_failure(error, images_attached=False)
    if refusal is not None:
        return refusal.kind != REFUSED
    return isinstance(
        error, (ImmichAPIError, ImmichStoppedAnswering, AccountReadFailed, SQLAlchemyError)
    )


class _Stop:
    """The cancellation check the fill runs under: the deadline, then a film somebody started."""

    def __init__(
        self, deadline: datetime, clock: Callable[[], datetime], busy: Callable[[], bool]
    ) -> None:
        self._deadline = deadline
        self._clock = clock
        self._busy = busy
        self._probed: datetime | None = None
        self.reason: FillEnd | None = None

    def __call__(self) -> None:
        if self.reason is not None:
            raise PipelineCancelled(self.reason.value)
        now = self._clock()
        if now >= self._deadline:
            self.reason = FillEnd.DEADLINE
        elif self._probed is None or now - self._probed >= _PROBE_EVERY:
            self._probed = now
            if self._busy():
                self.reason = FillEnd.YIELDED
        if self.reason is not None:
            raise PipelineCancelled(self.reason.value)


def _asset(source: Source) -> Asset:
    return source.asset if isinstance(source, VideoClipInfo) else source


def _id(source: Source) -> str:
    return _asset(source).id


def _taken(source: Source) -> datetime:
    return _asset(source).local_taken_at


def month_window(month: str) -> DateRange:
    """The calendar month `YYYY-MM` names, first day to last."""
    year, number = (int(part) for part in month.split("-"))
    return custom_range(
        date(year, number, 1), date(year, number, calendar.monthrange(year, number)[1])
    )


def _survey_eligible(client, config: Config, window: DateRange) -> Sequence[Source]:
    from immich_memories.analysis.preparation.scope import eligible_source

    return eligible_source(client, config, [window])[2]


def _prepare(client, config: Config, assets: Sequence[Source]) -> PreparationResult:
    from immich_memories.analysis.preparation.scope import run_preparation

    return run_preparation(client, config, assets)[1]


def _read_faces(client, store: Store, asset_ids: Sequence[str], workers: int) -> None:
    from immich_memories.free_text.face_reads import ImmichFaceReader

    ImmichFaceReader(client, store, workers=workers).face_counts(asset_ids)


def _bank_month_readings(client, config: Config, month: str) -> bool:
    """Bank one month's episode readings and account, as `prepare --overviews` does.

    False when the month had episodes and none could be read: the text model is not answering.
    """
    from immich_memories.analysis.preparation.scope import eligible_source
    from immich_memories.analysis.runtime.period_accounts import catalogue_prepared_window
    from immich_memories.analysis.sources.album_index import ALBUM_MEMBERS_NAME, RunAlbumNames

    scope, sources, assets = eligible_source(client, config, [month_window(month)])
    if not assets:
        return True
    catalogue, unread = catalogue_prepared_window(
        sources,
        scope=scope,
        config=config,
        albums=RunAlbumNames(client, memo_path=config.cache.cache_path / ALBUM_MEMBERS_NAME),
        client=client,
    )
    return bool(catalogue.months) or not unread


@dataclass(frozen=True)
class FillPorts:
    """The fill's boundaries: Immich reads, and the preparation `prepare` itself runs."""

    survey: Callable[[Any, Config, DateRange], Sequence[Source]] = _survey_eligible
    prepare: Callable[[Any, Config, Sequence[Source]], PreparationResult] = _prepare
    read_faces: Callable[[Any, Store, Sequence[str], int], None] = _read_faces
    bank_readings: Callable[[Any, Config, str], bool] = _bank_month_readings


@dataclass
class _Month:
    key: str
    sources: tuple[Source, ...]
    wants_reading: bool


@dataclass
class _Owed:
    facts: set[str] = field(default_factory=set)
    faces: set[str] = field(default_factory=set)

    def of(self, ids: Sequence[str]) -> set[str]:
        return {asset_id for asset_id in ids if asset_id in self.facts or asset_id in self.faces}


class LibraryFill:
    """One fill over one library: survey what is owed, then prepare it newest first."""

    def __init__(  # noqa: PLR0913 - each argument is one boundary the fill crosses
        self,
        client,
        config: Config,
        store: Store,
        *,
        deadline: datetime,
        busy: Callable[[], bool],
        clock: Callable[[], datetime],
        ports: FillPorts | None = None,
    ) -> None:
        self._client = client
        self._config = config
        self._store = store
        self._deadline = deadline
        self._clock = clock
        self._ports = ports or FillPorts()
        self._stop = _Stop(deadline, clock, busy)
        self._owed = _Owed()
        self._months: list[_Month] | None = None
        self._prepared = 0
        self._readings = 0
        self._readings_skipped = 0
        self._reached: str | None = None
        self._captions_checked = False

    def run(self) -> FillReport:
        """Prepare until nothing is owed, the deadline passes or somebody starts a film."""
        started = self._clock()
        ended = FillEnd.DONE
        try:
            with cancellation_scope(self._stop):
                self._months = self._survey()
                for month in self._months:
                    self._fill_month(month)
        except PipelineCancelled:
            ended = self._stop.reason or FillEnd.DEADLINE
        except _EndpointDown as down:
            logger.warning(
                "Library preparation: %s did not answer; it ends here and resumes next time",
                ", ".join(down.producers),
            )
            ended = FillEnd.ENDPOINT
        except Exception as error:  # WHY: keep what was prepared; the text can hold config values
            logger.warning("Library preparation ended on %s", _where(error))
            ended = FillEnd.ERROR
        return self._report(started, ended)

    def _refuse_unreachable_captions(self) -> None:
        from immich_memories.preflight import CheckStatus, check_caption_endpoint

        if check_caption_endpoint(self._config).status is CheckStatus.ERROR:
            raise _EndpointDown(("the caption service",))

    def _wants_readings(self) -> bool:
        return self._config.editorial.resolve_reader(self._config.llm.model) != "rules"

    def _survey(self) -> list[_Month]:
        """Every month of the library with its eligible pictures, newest first."""
        from immich_memories.store.library_catalogue import CatalogueStore

        today = self._clock().date()
        by_month: dict[str, list[Source]] = {}
        for year in sorted(set(self._client.get_available_years()), reverse=True):
            if year > today.year:
                continue
            self._stop()
            window = custom_range(date(year, 1, 1), min(date(year, 12, 31), today))
            for source in self._ports.survey(self._client, self._config, window):
                by_month.setdefault(f"{_taken(source):%Y-%m}", []).append(source)
        readings = self._wants_readings()
        accounts = CatalogueStore(self._store)
        months = []
        for key in sorted(by_month, reverse=True):
            sources = tuple(sorted(by_month[key], key=_taken, reverse=True))
            self._note_owed(sources)
            wants = readings and accounts.fullest("month", key) is None
            months.append(_Month(key, sources, wants))
        return months

    def _note_owed(self, sources: Sequence[Source]) -> None:
        from immich_memories.analysis.preparation.scope import owed_by_producer
        from immich_memories.store.editorial_preparation import faces_unread

        ids = [_id(source) for source in sources]
        wanted = set(ids)
        owed_now = set().union(*owed_by_producer(self._config, self._store, sources).values())
        self._owed.facts = (self._owed.facts - wanted) | owed_now
        self._owed.faces = (self._owed.faces - wanted) | set(faces_unread(self._store, ids))

    def _fill_month(self, month: _Month) -> None:
        owed = [source for source in month.sources if self._owed.of([_id(source)])]
        if owed or month.wants_reading:
            self._reached = month.key
        for batch in _batches(owed, BATCH):
            self._stop()
            self._fill_batch(batch)
        if not month.wants_reading or self._owed.of([_id(source) for source in month.sources]):
            return
        self._stop()
        self._read_month(month)

    def _read_month(self, month: _Month) -> None:
        """Bank one month's readings; one that raises is left owed and the older ones go on."""
        from immich_memories.analysis.judgments.text_failures import reader_unreachable

        try:
            answered = self._ports.bank_readings(self._client, self._config, month.key)
        except Exception as error:  # WHY: one month's bad data must not end every night here
            if reader_unreachable(error):
                raise _EndpointDown(("the text model",)) from error
            if _ends_every_month(error):
                raise
            logger.warning(
                "Library preparation: the readings of %s were skipped on %s",
                month.key,
                _where(error),
            )
            self._readings_skipped += 1
            return
        if not answered:
            raise _EndpointDown(("the text model",))
        month.wants_reading = False
        self._readings += 1

    def _fill_batch(self, batch: Sequence[Source]) -> None:
        ids = [_id(source) for source in batch]
        before = self._owed.of(ids)
        facts = [source for source in batch if _id(source) in self._owed.facts]
        result: PreparationResult | None = None
        if facts and not self._captions_checked:
            # Asked once, and only when there is something to prepare: a down service ends
            # the fill before a pass is spent finding out.
            self._refuse_unreachable_captions()
            self._captions_checked = True
        try:
            if facts:
                result = self._ports.prepare(self._client, self._config, facts)
            if unread := [asset_id for asset_id in ids if asset_id in self._owed.faces]:
                workers = self._config.analysis.download_workers
                self._ports.read_faces(self._client, self._store, unread, workers)
        finally:
            # What the store now holds is what was prepared, a stop mid-pass included.
            self._note_owed(batch)
            self._prepared += len(before - self._owed.of(ids))
        if result is not None:
            _raise_if_down(result, facts, self._owed.facts)

    def _report(self, started: datetime, ended: FillEnd) -> FillReport:
        months = self._months
        surveyed = months is not None
        return FillReport(
            started_at=started,
            finished_at=self._clock(),
            deadline=self._deadline,
            ended=ended,
            prepared=self._prepared,
            remaining=len(self._owed.facts | self._owed.faces) if surveyed else None,
            readings=self._readings,
            readings_remaining=(
                sum(month.wants_reading for month in months) if months is not None else None
            ),
            reached=self._reached,
            readings_skipped=self._readings_skipped,
        )


def _batches(items: Sequence[Source], size: int) -> Iterator[Sequence[Source]]:
    for start in range(0, len(items), size):
        yield items[start : start + size]


def _raise_if_down(result: PreparationResult, asked: Sequence[Source], owed: set[str]) -> None:
    """A pass that prepared none of what it was asked and failed says its service is down.

    Pictures Immich itself won't serve don't count: no service can prepare them, and one left
    alone in a pass must not end every night's fill at the same place. Nor does a Live Photo
    clip Immich won't serve: its failure names the clip, not a picture asked or a service.
    """
    asked_ids = {_id(source) for source in asked}
    servable = [s for s in asked if _id(s) not in result.unservable_sources]
    prepared_none = bool(servable) and all(_id(source) in owed for source in servable)
    own = [key for key in result.failures if key.partition(":")[2] in ("", *asked_ids)]
    if result.producer_failures or (own and prepared_none):
        raise _EndpointDown(sorted({key.split(":", 1)[0] for key in result.failures}))


def _now() -> datetime:
    return datetime.now(tz=UTC)


def fill_after(
    config: Config,
    attempt: AutomationAttempt,
    result: AutoRunResult,
    automation_lease: Callable[[], AutomationLease],
    fill: Callable[..., FillReport],
) -> AutoRunResult:
    """Prepare the library after a scheduled run's decision, until `prepare_hours` from its start.

    Not after a run that never decided anything: a cooldown skip or a lease held elsewhere.
    """
    from immich_memories.automation.models import ALREADY_RUNNING, COOLDOWN_ACTIVE, AutoOutcome

    hours = config.automation.prepare_hours
    if hours <= 0 or (
        result.outcome is AutoOutcome.SKIPPED
        and result.reason in (COOLDOWN_ACTIVE, ALREADY_RUNNING)
    ):
        return result
    store = open_store(config)
    report = fill(
        config,
        deadline=attempt.started_at + timedelta(hours=hours),
        busy=lambda: manual_work_running(store, automation_lease().held_elsewhere),
    )
    return replace(result, library_fill=report)


def fill_library(
    config: Config,
    *,
    deadline: datetime,
    busy: Callable[[], bool],
    clock: Callable[[], datetime] = _now,
    ports: FillPorts | None = None,
) -> FillReport:
    """Run one fill against the configured Immich and store, keep its report, and log it.

    Never raises: whatever goes wrong ends the fill, which a film run has already finished
    before. The error is logged by its type and where it was raised, never its text, which can
    carry config values.
    """
    from immich_memories.api.accounts import open_accounts
    from immich_memories.config.models.resources import PRIMARY_ACCOUNT

    started = clock()
    store = open_store(config)
    try:
        account = open_accounts(config.immich, [PRIMARY_ACCOUNT])[PRIMARY_ACCOUNT]
        try:
            fill = LibraryFill(
                account.client,
                config,
                store,
                deadline=deadline,
                busy=busy,
                clock=clock,
                ports=ports,
            )
            report = fill.run()
        finally:
            account.client.close()
    except Exception as error:  # WHY: the film this follows is already done; never fail it
        logger.warning("Library preparation ended on %s", _where(error))
        report = FillReport(
            started_at=started,
            finished_at=clock(),
            deadline=deadline,
            ended=FillEnd.ERROR,
            prepared=0,
            remaining=None,
        )
    logger.info("%s", report.line())
    try:
        remember_fill(store, report)
    except Exception as error:  # WHY: a report that cannot be kept must not fail the run either
        logger.warning("Library preparation report not kept: %s", type(error).__name__)
    return report
