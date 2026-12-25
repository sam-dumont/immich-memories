"""The reads behind the season, holiday, album, backfill and per-person month detectors.

Each one is scoped to what a detector has already decided is due, and none of them may end
discovery: a server that cannot answer one of these questions costs that detector its
candidate, with the reason in `auto suggest`, not the nightly run.
"""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from functools import partial
from typing import Any, TypeVar

from immich_memories.analysis.sources.album import fetch_album_media
from immich_memories.api.album_refs import album_ref
from immich_memories.api.models import Asset
from immich_memories.automation.album_detector import AlbumDetector
from immich_memories.automation.album_trips import AlbumTrips, album_films, read_album_trips
from immich_memories.automation.calendar_detectors import birthday_film_windows
from immich_memories.automation.candidates import guarded_detector
from immich_memories.automation.material import (
    Window,
    days_in,
    person_days_in,
    pictures_in,
)
from immich_memories.automation.reasons import Reason, because, named
from immich_memories.automation.season_holiday_detectors import HolidayDetector, SeasonDetector
from immich_memories.automation.special_day_detector import SpecialDayDue
from immich_memories.config.loader import Config
from immich_memories.config.models.automation import AutomationConfig
from immich_memories.timeperiod import DateRange

logger = logging.getLogger(__name__)

_T = TypeVar("_T")

# A birthday under this many pictures is dropped without asking how many days they span.
_BIRTHDAY_MIN_PICTURES = 50
# Discovery looks for trips in the trailing year.
_TRIPS_LOOK_BACK = timedelta(days=366)


@dataclass(frozen=True)
class ExtraPlan:
    """What discovery knows before it reads: the questions the detectors may ask."""

    auto_cfg: AutomationConfig
    today: date
    hemisphere: str | None
    country: str | None
    generated_keys: Collection[str]
    # Account, local person id -> canonical id, as the people store binds them.
    canon: Mapping[tuple[str, str], str]
    # Every Immich person id the registry calls close, under any account.
    close_ids: Collection[str]
    birth_dates: Callable[[str, list], dict[str, date]]
    # The catalogued days whose anniversary is near, and how many of one's pictures a film may
    # use, read through one account's client.
    special_days: Sequence[SpecialDayDue] = ()
    usable_pictures: Callable[[Any, SpecialDayDue, str | None], int] | None = None


@dataclass
class ExtraReads:
    """What the new detectors consume, merged over every account read."""

    albums: list[dict[str, Any]] = field(default_factory=list)
    user_id: str | None = None
    # Which of the albums are a trip, and the journeys that already have a film.
    album_trips: AlbumTrips = field(default_factory=AlbumTrips)
    season_days: dict[Window, dict[date, int]] = field(default_factory=dict)
    holiday_days: dict[Window, dict[date, int]] = field(default_factory=dict)
    person_days: dict[str, dict[date, int]] = field(default_factory=dict)
    birthday_days: dict[str, set[date]] = field(default_factory=dict)
    # Memory key -> the due day's usable pictures; None once an account could not be read.
    special_day_pictures: dict[str, int | None] = field(default_factory=dict)
    closeness: dict[str, float] = field(default_factory=dict)
    close_ids: Collection[str] = ()
    country: str | None = None
    notes: list[str] = field(default_factory=list)


def read_account_extras(
    client: Any,
    account: str,
    user_id: str | None,
    people: list,
    birthday_counts: Mapping[str, int],
    plan: ExtraPlan,
    primary: bool,
    into: ExtraReads,
    months: Mapping[str, int] | None = None,
) -> None:
    """Add one account's answers to ``into``; a failed read adds a note instead.

    ``months`` is the account's pictures per month from the timeline, when the caller has it:
    a holiday is not read in a year whose month holds nothing.
    """
    cfg = plan.auto_cfg
    # Deciding what is due is detector code: a fault there costs that detector alone.
    if cfg.detect_seasons:
        guarded_detector(
            "season", into.notes, partial(_read_season, client, user_id, plan, into), None
        )
    if cfg.detect_holidays:
        guarded_detector(
            "holiday",
            into.notes,
            partial(_read_holidays, client, user_id, plan, into, months),
            None,
        )
    if cfg.detect_albums and primary:
        albums = _guard(named("the albums", "Album"), partial(_albums_of, client), into.notes)
        into.albums, into.user_id = albums or [], user_id
    if cfg.detect_person_monthly:
        guarded_detector(
            "person month",
            into.notes,
            partial(_read_person_months, client, account, people, plan, into),
            None,
        )
    guarded_detector(
        "special day",
        into.notes,
        partial(_read_special_days, client, user_id, plan, into),
        None,
    )
    guarded_detector(
        "birthday",
        into.notes,
        partial(_read_birthday_days, client, account, people, birthday_counts, plan, into),
        None,
    )


def read_trip_albums(
    client: Any,
    config: Config,
    plan: ExtraPlan,
    into: ExtraReads,
) -> None:
    """Say in ``into`` which albums are trips, so an album and a trip film are never doubles.

    Reads the albums automation would propose and the filmed ones of the last year, the only
    ones a trip proposal could double, a few new ones a night (`album_trips.MAX_READS`).
    Without albums or a home base it asks Immich for nothing.
    """
    into.album_trips = guarded_detector(
        "album trip",
        into.notes,
        partial(_album_trips, client, config, plan, into),
        AlbumTrips(),
    )


def _album_trips(
    client: Any,
    config: Config,
    plan: ExtraPlan,
    reads: ExtraReads,
) -> AlbumTrips:
    auto_cfg = config.automation
    if config.trips.home is None:
        return AlbumTrips()
    albums = reads.albums
    if not auto_cfg.detect_albums and auto_cfg.detect_trips and album_films(plan.generated_keys):
        # A film made of an album still counts while automation proposes none.
        albums = _albums_of(client)
    due = AlbumDetector().detect(
        reads.albums,
        reads.user_id,
        plan.generated_keys,
        plan.today,
        include_shared=auto_cfg.include_shared_albums,
    )

    def pictures(album: Mapping[str, Any]) -> list[Asset]:
        media = fetch_album_media(
            client,
            album_ref(dict(album)),
            config=config,
            use_live_photos=config.analysis.include_live_photos,
            use_photos=config.photos.enabled,
        )
        return [*media.videos, *media.photos]

    return read_album_trips(
        albums,
        plan.generated_keys,
        config.trips,
        due={c.extra_params["album_id"] for c in due.candidates},
        since=plan.today - _TRIPS_LOOK_BACK,
        read=pictures,
        memo_path=config.cache.cache_path / "trip-inputs" / "album-trips.private.json",
    )


def _read_special_days(client: Any, user_id: str | None, plan: ExtraPlan, into: ExtraReads) -> None:
    if plan.usable_pictures is None:
        return
    for due in plan.special_days:
        counted = _guard(
            named("a special day's pictures", "Special day"),
            partial(plan.usable_pictures, client, due, user_id),
            into.notes,
        )
        before = into.special_day_pictures.get(due.memory_key, 0)
        into.special_day_pictures[due.memory_key] = (
            None if counted is None or before is None else before + counted
        )


def _read_season(client: Any, user_id: str | None, plan: ExtraPlan, into: ExtraReads) -> None:
    due = SeasonDetector().due(plan.today, plan.hemisphere, plan.generated_keys)
    if due is not None:
        counted = _guard(
            named("the season's pictures", "Season"),
            lambda: days_in([client], due.window, owner_id=user_id),
            into.notes,
        )
        _sum_days(into.season_days.setdefault(due.window, {}), counted or {})


def _read_holidays(
    client: Any,
    user_id: str | None,
    plan: ExtraPlan,
    into: ExtraReads,
    months: Mapping[str, int] | None = None,
) -> None:
    """Pictures per day around each due holiday, in every year the library could hold it.

    A year whose month holds nothing (`months`, the timeline's own buckets) costs no read, and
    a year with nothing on the day itself costs one count: only a day that holds pictures has
    the days around it read, since only that day can stand out.
    """
    # Each account counts its own pictures, so one a partner shares is not counted twice.
    for due in HolidayDetector().due(
        plan.today, plan.country, plan.auto_cfg.extra_holidays, plan.generated_keys
    ):
        for day in due.days:
            window = due.window_of(day)
            if months is not None and not _month_holds_pictures(months, window):
                continue
            on_the_day = _guard(
                named("a holiday's pictures", "Holiday"),
                partial(pictures_in, [client], (day, day), owner_id=user_id),
                into.notes,
            )
            if not on_the_day:
                continue
            counted = _guard(
                named("a holiday's pictures", "Holiday"),
                partial(days_in, [client], window, owner_id=user_id),
                into.notes,
            )
            _sum_days(into.holiday_days.setdefault(window, {}), counted or {day: on_the_day})


def _month_holds_pictures(months: Mapping[str, int], window: Window) -> bool:
    first, last = window
    keys = {f"{first.year}-{first.month:02d}", f"{last.year}-{last.month:02d}"}
    return any(months.get(key, 0) for key in keys)


def _read_person_months(
    client: Any, account: str, people: list, plan: ExtraPlan, into: ExtraReads
) -> None:
    window = _person_window(plan.today)
    for person in people:
        if not person.name or person.id not in plan.close_ids:
            continue
        canonical = plan.canon.get((account, person.id), person.id)
        counted = _guard(
            named("a close person's pictures", "Person month"),
            partial(person_days_in, [(client, person.id)], window),
            into.notes,
        )
        _sum_days(into.person_days.setdefault(canonical, {}), counted or {})


def _read_birthday_days(
    client: Any,
    account: str,
    people: list,
    birthday_counts: Mapping[str, int],
    plan: ExtraPlan,
    into: ExtraReads,
) -> None:
    """The days a birthday film's pictures were taken on, for the ones that have enough."""
    births = plan.birth_dates(account, people)
    for person in people:
        windows = (
            birthday_film_windows(births[person.id], plan.today) if person.id in births else None
        )
        if not windows or birthday_counts.get(person.id, 0) < _BIRTHDAY_MIN_PICTURES:
            continue
        canonical = plan.canon.get((account, person.id), person.id)
        for window in windows:
            counted = _guard(
                named("a birthday's pictures", "Person Spotlight"),
                partial(_person_days_in_range, client, person.id, window),
                into.notes,
            )
            if counted:
                # No answer is not zero days: the detector then judges on pictures alone.
                into.birthday_days.setdefault(canonical, set()).update(counted)


def _albums_of(client: Any) -> list[dict[str, Any]]:
    return client.get_albums()


def _person_days_in_range(client: Any, person_id: str, window: DateRange) -> dict[date, int]:
    return person_days_in([(client, person_id)], (window.start.date(), window.end.date()))


def _person_window(today: date) -> Window:
    """From the first of the month three completed months back to the end of the last one."""
    year, month = today.year, today.month
    for _ in range(3):
        year, month = (year - 1, 12) if month == 1 else (year, month - 1)
    return date(year, month, 1), date(today.year, today.month, 1) - date.resolution


def _sum_days(into: dict[date, int], more: Mapping[date, int]) -> None:
    counted = Counter(into)
    counted.update(more)
    into.clear()
    into.update(counted)


def _guard(what: Reason, read: Callable[[], _T], notes: list[str]) -> _T | None:
    try:
        return read()
    except Exception as exc:  # WHY: one unanswered question must not end the nightly run
        logger.warning("Could not read %s: %s", what, exc)
        notes.append(
            because(
                "Could not read {what} from Immich ({error}); that detector skipped",
                what=what,
                error=type(exc).__name__,
            )
        )
        return None
