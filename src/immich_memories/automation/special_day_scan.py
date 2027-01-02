"""Scanning a library for days worth resurfacing.

Lives here rather than in a script because it is meant to run on a schedule:
the point of the catalogue is a memory nobody asked for — five years to the
day since the wedding, ten since the race — and that needs the days found in
advance, not while a video is waiting to render.

A day is proposed only when the library knows what it was the occasion of
(`special_days.occasion`), a close family birth or birthday, an event its
pictures show or a standout recorded outing. Every day inside a trip belongs to the trip film, and every holiday to the
holiday film.
"""

from __future__ import annotations

import copy
import logging
from dataclasses import dataclass, replace
from datetime import date, datetime
from typing import TYPE_CHECKING, Any, Literal, NamedTuple

from immich_memories.analysis.corpus.picture_copies import picture_copies, starred_keepers
from immich_memories.analysis.judgments.reader_concurrency import iter_reader_jobs
from immich_memories.analysis.llm.providers import reader_concurrency
from immich_memories.analysis.places.trip_detection import detect_trips
from immich_memories.analysis.sources.event_scope import SpecialEventAdmission
from immich_memories.analysis.special_days.detection import (
    active_hours,
    candidate_days,
    capture_clock,
    days_covered_by_trips,
    pictures_inside,
    run_extent,
)
from immich_memories.analysis.special_days.event_title import (
    EVENT_TITLE_VERSION,
    EventTitle,
    ReaderFailed,
)
from immich_memories.analysis.special_days.occasion import (
    MIN_FILM_SECONDS,
    Born,
    Occasion,
    extent,
    filmable_seconds,
    occasion_of,
    pictures_of,
    stretches_of,
)
from immich_memories.automation.season_holiday_detectors import holiday_film_days
from immich_memories.config.models.analysis import AnalysisConfig
from immich_memories.config.models.automation import TripsConfig
from immich_memories.config.models.render import PhotoConfig
from immich_memories.memory_types.date_builders import resolve_holiday
from immich_memories.titles.film_title import occasion_title

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

    from immich_memories.db import Store
    from immich_memories.tracks.film import RecordedOutings
    from immich_memories.tracks.matching import Standout

logger = logging.getLogger(__name__)

# Stamped onto every catalogue row, so a day judged by an older scan reads as stale.
SCAN_VERSION = f"special-day-occasion-first-v2+{EVENT_TITLE_VERSION}"


@dataclass(frozen=True)
class DiscoveredDay:
    """What the scan made of one candidate day.

    Usually a day worth a memory of its own. With `judged` false it is a day
    the scan reached and could not read: the catalogue records those so a
    later run knows they were not simply missed, and no reader offers them.
    """

    day: date
    title: str
    subtitle: str
    what: str
    photos: int
    window: tuple[datetime, datetime] | None
    # How long the day stayed awake, and when it did. The run is keyed by the
    # date it began and can end on another one, so its extent is the only
    # honest scope for a memory of it — the calendar day stops at midnight.
    active_hours: int = 0
    run_start: datetime | None = None
    run_end: datetime | None = None
    event_id: str | None = None
    asset_ids: tuple[str, ...] = ()
    event_admission: SpecialEventAdmission | None = None
    judged: bool = True
    unjudged_because: str = ""
    # How many of the day's pictures the recorded window holds, against `photos`.
    # Zero means a scan from before #1067 that never counted, so its window is
    # taken as written; every other row can be checked without re-fetching the
    # day. With no window the whole day is the scope, so this equals `photos`.
    window_photos: int = 0
    # Which scan produced this. Empty means a scan from before #1065, which
    # stamped nothing and asked a question a pleasant afternoon answered yes to.
    prompt_version: str = ""
    app_version: str = ""
    # The language the title was written in. Empty is a scan from before #2667, which wrote
    # English whatever the install's language.
    locale: str = ""
    # What the day was the occasion of. None is a row from a scan before occasions came first.
    occasion: Occasion | None = None


def holiday_dates(
    year: int,
    also_skip: Iterable[str] = (),
    *,
    country: str = "US",
    household: Iterable[str] = (),
) -> set[date]:
    """The dates the holiday film owns in ``year``, and the ones ``--also-skip`` adds.

    Nothing is defined here: the holiday film's own days (`holiday_film_days`: the celebrated
    holidays, the home country's calendar and `automation.extra_holidays`), plus any date or
    holiday name the scan was told to skip, read the way `generate --holiday` reads one.
    """
    dates = set(holiday_film_days(year, country, tuple(household)))
    for name in also_skip:
        try:
            dates.add(resolve_holiday(name, year, country=country))
        except ValueError:
            logger.debug("Not a holiday this build knows: %r", name)
    return dates


def _one_file_per_picture(assets: list) -> list:
    """Each picture once, from its full-size file, with a star any of its files carries.

    A shared album stores a curated picture twice, the camera's file and a smaller copy under
    the same name at the same instant, and discovery counted both: a day looked twice its size.
    The fold is the editor's own (`corpus.picture_copies`); a file with no name is never folded.
    """
    named = [asset for asset in assets if getattr(asset, "original_file_name", None)]
    copies = picture_copies(named)
    if not copies:
        return assets
    starred = starred_keepers(copies, named)
    logger.info(
        "%d of %d files are other files of a picture; each counts once", len(copies), len(assets)
    )
    return [
        _with_star(asset) if asset.id in starred else asset
        for asset in assets
        if asset.id not in copies
    ]


def _with_star(asset: Any) -> Any:
    starred = copy.copy(asset)
    starred.is_favorite = True
    return starred


def _shot_here(assets: list, analysis_config: Any) -> list:
    """Whatever of this year the library's own camera made.

    Pictures sent by someone else or saved, screen recordings and the other excluded sources
    never make a day: their time is when they were saved, and a film cannot use them.
    """
    from immich_memories.analysis.corpus.name_filter import not_on_the_timeline, not_shot_here

    # What Immich hides or archives is no film's material, starred or not: a Live Photo's video
    # half is listed beside its still and counted one picture twice.
    assets = [asset for asset in assets if not not_on_the_timeline(asset)]
    if analysis_config is None:
        return assets
    patterns = getattr(analysis_config, "exclude_filename_patterns", ())
    stills_need_a_camera = getattr(analysis_config, "exclude_stills_without_camera_exif", False)
    kept = [
        asset
        for asset in assets
        if not not_shot_here(asset, patterns=patterns, stills_need_a_camera=stills_need_a_camera)
    ]
    if len(kept) < len(assets):
        logger.info(
            "Source filter: %d of %d assets were not shot here",
            len(assets) - len(kept),
            len(assets),
        )
    return kept


# On the no-model tier, the order a year's few days are kept in.
_STRONGEST_FIRST = ("birth", "birthday", "outing")


def scan_year(
    assets: list,
    *,
    llm_config: Any,
    home: tuple[float, float] | None,
    extra_holidays: Iterable[str] = (),
    analysis_config: Any = None,
    trips_config: TripsConfig | None = None,
    captions: Mapping[str, str] | None = None,
    judgments: Store | None = None,
    still_seconds: float | None = None,
    reader: Literal["model", "rules"] = "model",
    per_year: int = 6,
    country: str = "US",
    locale: str = "en",
    births: Mapping[date, Sequence[Born]] | None = None,
    activities: Mapping[str, str] | None = None,
    household_holidays: Iterable[str] = (),
    first_names: bool = True,
    tracks: RecordedOutings | None = None,
) -> list[DiscoveredDay]:
    """The days of one year's assets that were an occasion, each titled in `locale`'s language.

    Every run of activity off a trip and off a holiday is asked what the library knows it was
    the occasion of (`occasion.occasion_of`); a run with no occasion is not proposed, and one a
    film of 30 seconds cannot be cut from is dropped. The holiday film's dates
    (`holiday_dates`: `household_holidays` are `automation.extra_holidays`, `extra_holidays`
    the `--also-skip` dates) are kept out the way a trip's are, whatever their pictures show.
    A birth or a birthday is titled by the app (`film_title.occasion_title`), naming only the
    people it is about, by first name unless `first_names` is off. An event is titled by
    the reader from its pictures' facts, naming no one (`event_title.EventTitle`); an event it
    cannot name is not kept, and one it could not be asked about is recorded unjudged.

    With `reader="rules"` (no model configured) nothing is asked: events have no one to name
    them. The year keeps its `per_year` births, birthdays and outings in that order. `births`
    are the days close family were born on (`occasion.close_family_births`); `activities` maps
    asset ids to the activity head's label, a fact an event's title is written from.

    Anything generation would throw away is removed first, so the scan judges the same library
    a memory could actually be cut from.
    """
    assets = _shot_here(_one_file_per_picture(assets), analysis_config) if assets else []
    if not assets:
        return []
    trips = trips_config or TripsConfig()
    year = capture_clock(assets[0]).year
    away = _trip_dates(assets, home, trips)
    held = holiday_dates(year, extra_holidays, country=country, household=household_holidays)
    filmable = _Filmable(
        PhotoConfig().duration if still_seconds is None else still_seconds,
        (analysis_config or AnalysisConfig()).optimal_clip_duration,
    )
    proposed = _proposed(
        candidate_days(assets, away_days=away | held),
        births={born: tuple(people) for born, people in (births or {}).items()},
        home=home,
        away_km=trips.min_distance_km,
        filmable=filmable,
        app_named_only=reader == "rules",
        outings=tracks.in_year(year, assets, captions or {}) if tracks else {},
    )
    logger.info(
        "%d: %d occasions; %d dates are trips', %d the holiday film's",
        year,
        len(proposed),
        len(away),
        len(held),
    )
    if reader == "rules":
        proposed = _strongest(proposed, per_year)
    name_event = (
        None
        if reader == "rules" or llm_config is None
        else EventTitle(llm_config, judgments, locale, home, captions, activities or {})
    )
    named = iter_reader_jobs(
        None,
        lambda _reader, entry: _named(entry, name_event, locale, first_names, filmable, judgments),
        proposed,
        limit=reader_concurrency(llm_config) if name_event is not None else 1,
    )
    return sorted(
        (outcome for _entry, outcome in named if outcome is not None), key=lambda e: e.day
    )


class _Proposed(NamedTuple):
    day: date
    items: list
    occasion: Occasion
    outing: _Proposed | None = None


@dataclass(frozen=True)
class _Filmable:
    """Whether a film of these pictures can run `MIN_FILM_SECONDS`."""

    still_seconds: float
    clip_seconds: float

    def __call__(self, pictures: list) -> bool:
        seconds = filmable_seconds(
            pictures, still_seconds=self.still_seconds, clip_seconds=self.clip_seconds
        )
        return seconds >= MIN_FILM_SECONDS


def _trip_dates(assets: list, home: tuple[float, float] | None, trips: TripsConfig) -> set[date]:
    """The dates a trip owns; none without a home to be away from."""
    if not home:
        return set()
    # Dates only: the trip's name is never read here, and asking for one
    # is a live request per trip for every year of the scan.
    return days_covered_by_trips(
        detect_trips(
            assets,
            *home,
            min_distance_km=trips.min_distance_km,
            min_duration_days=trips.min_duration_days,
            max_gap_days=trips.max_gap_days,
            name_locations=False,
        )
    )


def _proposed(
    runs: Mapping[date, list],
    *,
    births: Mapping[date, tuple[Born, ...]],
    home: tuple[float, float] | None,
    away_km: float,
    filmable: _Filmable,
    app_named_only: bool,
    outings: Mapping[date, Standout],
) -> list[_Proposed]:
    """The runs that were an occasion a film can be cut from."""
    proposed: list[_Proposed] = []
    for day, items in runs.items():
        occasion = occasion_of(day, items, births=births, home=home, away_km=away_km)
        if occasion is None or occasion.kind == "event":
            outing = _filmable_outing(day, outings.get(day), items, filmable)
            if occasion and not app_named_only:
                proposed.append(_Proposed(day, items, occasion, outing))
            elif outing:
                proposed.append(outing)
            continue
        if not filmable(pictures_of(occasion, items)):
            logger.info("%s, a %s, dropped for want of material to film", day, occasion.kind)
            continue
        proposed.append(_Proposed(day, items, occasion))
    return proposed


def _filmable_outing(
    day: date, recording: Standout | None, items: list, filmable: _Filmable
) -> _Proposed | None:
    if recording is None:
        return None
    outing = Occasion("outing", window=recording.window)
    members = [item for item in items if item.id in recording.members]
    return _Proposed(day, members, outing) if filmable(members) else None


def _strongest(proposed: list[_Proposed], per_year: int) -> list[_Proposed]:
    """The year's `per_year` strongest days: births, birthdays, outings, the most pictures first
    within each."""
    ranked = sorted(
        proposed,
        key=lambda entry: (_STRONGEST_FIRST.index(entry.occasion.kind), -len(entry.items)),
    )
    return sorted(ranked[:per_year], key=lambda entry: entry.day)


def _named(
    entry: _Proposed,
    name_event: EventTitle | None,
    locale: str,
    first_names: bool,
    filmable: _Filmable,
    judgments: Store | None,
) -> DiscoveredDay | None:
    """The day's catalogue row with its title, or None when nothing can name it."""
    day, items, occasion, outing = entry
    if occasion.kind == "event":
        event = _named_event(day, items, occasion, name_event, locale, filmable)
        if outing is None or (event and event.judged):
            return event
        items, occasion = outing.items, outing.occasion
    if occasion.kind == "outing":
        from immich_memories.analysis.events.film import event_in_store
        from immich_memories.i18n import written_day

        title = written_day(day, locale, year=True)
        if judgments is not None:
            shown = {a.id: capture_clock(a).date() for a in pictures_of(occasion, items)}
            _, known = event_in_store(shown, judgments, locale=locale)
            title = known or title
        return _day_from(day, items, occasion, title, locale)
    title = occasion_title(occasion, locale=locale, first_names=first_names)
    return _day_from(day, items, occasion, title, locale)


def _named_event(
    day: date,
    items: list,
    occasion: Occasion,
    name_event: EventTitle | None,
    locale: str,
    filmable: _Filmable,
) -> DiscoveredDay | None:
    if name_event is None:
        return None
    try:
        events = _events_in(day, items, name_event, filmable)
    except ReaderFailed as failed:
        logger.warning("%s: an event left unjudged: %s", day, failed)
        return _unjudged(day, items, str(failed))
    if not events:
        logger.info("%s: no stretch of the day was an event; not kept", day)
        return None
    # One row per day. When the reader called several stretches events, the row keeps the
    # one with the most pictures, and the log names the others for the owner to judge.
    stretch, title = max(events, key=lambda event: len(event[0]))
    for other, other_title in events:
        if other is not stretch:
            start, end = extent(other)
            logger.info(
                "%s: another stretch was an event too, %s-%s (%d pictures): %r; "
                "the row keeps the one with the most pictures",
                day,
                f"{start:%H:%M}",
                f"{end:%H:%M}",
                len(other),
                other_title,
            )
    return _day_from(day, items, replace(occasion, window=extent(stretch)), title, locale)


def _events_in(
    day: date, items: list, name_event: EventTitle, filmable: _Filmable
) -> list[tuple[list, str]]:
    """Each stretch of the day a film could be cut from that the reader calls an event, with
    its title: one question per stretch, from that stretch's facts alone (#2772)."""
    events = []
    for stretch in stretches_of(items):
        if not filmable(stretch):
            continue
        title = name_event(stretch)
        start, end = extent(stretch)
        logger.info(
            "%s: stretch %s-%s (%d pictures): %s",
            day,
            f"{start:%H:%M}",
            f"{end:%H:%M}",
            len(stretch),
            repr(title) if title else "not an event",
        )
        if title:
            events.append((stretch, title))
    return events


def _unjudged(day: date, items: list, because: str) -> DiscoveredDay:
    """A day the scan reached and could not name: recorded so a later run knows it was not
    simply missed, and never offered as a memory."""
    from immich_memories import __version__

    return DiscoveredDay(
        day=day,
        title="",
        subtitle="",
        what="",
        photos=len(items),
        window=None,
        judged=False,
        unjudged_because=because,
        prompt_version=SCAN_VERSION,
        app_version=__version__,
    )


def _day_from(day: date, items: list, occasion: Occasion, title: str, locale: str) -> DiscoveredDay:
    """One occasion's catalogue row: its title, its run, and the event's window when it has one."""
    from immich_memories import __version__

    started, ended = run_extent(items) or (None, None)
    return DiscoveredDay(
        day=day,
        title=title,
        subtitle="",
        what="",
        photos=len(items),
        window=occasion.window,
        active_hours=active_hours(items),
        run_start=started,
        run_end=ended,
        window_photos=pictures_inside(occasion.window, items),
        prompt_version=SCAN_VERSION,
        app_version=__version__,
        locale=locale,
        occasion=occasion,
    )


def same_day_in(day: date, year: int) -> date:
    """The same calendar day in another year; 29 February falls back to the 28th."""
    try:
        return day.replace(year=year)
    except ValueError:
        return day.replace(year=year, day=28)


def anniversaries_due(
    catalogue: Iterable[DiscoveredDay],
    on: date,
    *,
    window_days: int = 3,
) -> list[tuple[DiscoveredDay, int]]:
    """Discovered days whose anniversary falls near a date, roundest first.

    Ten years reads louder than nine, which is the whole appeal of arriving
    unannounced.

    The candidate is looked for in the years either side of the check as well
    as its own. A day at the end of December has its anniversary a few days
    before a check in early January, and trying only the check's own year put
    that candidate 364 days away — while counting the years to the calendar
    year rather than to the anniversary itself, which read eleven years for a
    tenth.
    """
    due: list[tuple[DiscoveredDay, int]] = []
    for entry in catalogue:
        for year in (on.year - 1, on.year, on.year + 1):
            years = year - entry.day.year
            if years < 1:
                continue
            if abs((same_day_in(entry.day, year) - on).days) <= window_days:
                due.append((entry, years))
                break
    return sorted(
        due, key=lambda pair: (0 if pair[1] % 10 == 0 else 1 if pair[1] % 5 == 0 else 2, -pair[1])
    )
