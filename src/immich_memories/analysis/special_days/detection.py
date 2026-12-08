"""Runs of activity, the dates trips own, and the stretch of a day an event filled.

A day ends when the photographs stop for five hours, not at midnight, and a trip owns every date
it covers. What is left is read in `special_days.occasion`: a run is proposed only when the
library knows what it was the occasion of. This module says where an event sat inside its day,
which is one of those occasions (`event_window`, `window_that_holds_the_day`).

Measured on labelled days, how long a day stayed alive separates occasions from busy ordinary
days better than volume does:

    a long occasion    289 photos   18 active hours   +
    wedding party       48 photos   12 active hours   +
    track day          133 photos    7 active hours   +
    apartment viewing  258 photos    5 active hours   -
    street performer   413 photos    3 active hours   -
    work shoot         166 photos    1 active hour    -

and still not well enough to be a bar: most days an owner confirms as occasions are loud on one
other thing and quiet on these (#1093). No bar decides anything here.
"""

from __future__ import annotations

import collections
import operator
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from immich_memories.analysis.places.trip_detection import haversine_km

if TYPE_CHECKING:
    from collections.abc import Container, Iterable, Mapping
    from datetime import date, datetime


def capture_clock(asset: Any) -> datetime:
    """When a picture was taken, told on its own clock: the day and the hour Immich's
    timeline shows (#2355). A stand-in with no local clock reads its UTC instant."""
    return getattr(asset, "local_taken_at", None) or asset.file_created_at


def candidate_days(
    assets: Iterable,
    *,
    away_days: Container[date] = frozenset(),
) -> dict[date, list]:
    """Every run of activity, keyed by the date it began: no bar.

    A bar of twenty pictures across six active hours lost most confirmed occasions (a camp
    day of eighteen pictures, a renovation with nothing loud about it), because each is quiet
    on nearly every axis and loud on one (#1093). What a run was the occasion of is
    `special_days.occasion`'s to say; nothing here decides it.

    away_days are excluded: a holiday is full of days that clear every bar
    here, and a trip memory already tells that story end to end. What is left
    is the day that stands out from an ordinary run of them.

    Excluded date by date rather than run by run. A run is the occasion and can
    end on another date, so a night that began at home and ran into the morning
    a trip departed on used to carry the trip's first hours with it — and since
    the run's extent is what a memory of the day is scoped to, the film would
    have been cut across both. The trip owns its dates; what is left of the run
    is still this day's.
    """
    kept: dict[date, list] = {}
    for day, items in _runs_of_activity(assets).items():
        if day in away_days:
            continue
        if ours := [a for a in items if capture_clock(a).date() not in away_days]:
            kept[day] = ours
    return kept


def active_hours(items: Iterable) -> int:
    """How many hours of the clock a run put pictures in.

    Hours of the clock rather than hours elapsed: every number in this module's docstring was
    measured this way.
    """
    return len({capture_clock(a).hour for a in items})


def run_extent(items: Iterable) -> tuple[datetime, datetime] | None:
    """When a run's first and last pictures were taken.

    Not the calendar day's bounds: the run is the occasion, and one labelled
    day was a long occasion that ran 45 continuous hours, from one evening to the
    afternoon two dates later. Anything that scopes itself to the date the
    run began stops at midnight, part-way through what happened.
    """
    # On the pictures' own clock, so the dates a stored run reaches are the ones they showed.
    times = [capture_clock(a) for a in items]
    return (min(times), max(times)) if times else None


# A day ends when the photographs stop for this long, not at midnight. One
# labelled day was a long occasion that ran past midnight: the run began the evening
# before and ended the following afternoon as one continuous 45-hour run, and
# grouping by calendar date cut it into three, leaving the detector looking at
# the middle slice.
_NIGHT_GAP_HOURS = 5


def _runs_of_activity(assets: Iterable) -> dict[date, list]:
    """Group assets into runs separated by a long quiet gap.

    A wedding that goes past midnight, New Year, a party that starts
    at ten in the evening and ends at dawn — all of them are one occasion, and the
    calendar disagrees. Sleep is the honest boundary.

    Two runs can still begin on the same date — a morning of preparation, a
    long quiet afternoon, then the evening — and both belong to that date.
    Assigning rather than accumulating dropped the earlier one entirely, so a
    day could fall under a bar its two halves clear together.
    """
    dated = sorted(
        (a for a in assets if getattr(a, "file_created_at", None) is not None),
        key=lambda a: a.file_created_at,
    )
    runs: dict[date, list] = {}
    current: list = []
    for asset in dated:
        if (
            current
            and (asset.file_created_at - current[-1].file_created_at).total_seconds()
            > _NIGHT_GAP_HOURS * 3600
        ):
            runs.setdefault(capture_clock(current[0]).date(), []).extend(current)
            current = []
        current.append(asset)
    if current:
        runs.setdefault(capture_clock(current[0]).date(), []).extend(current)
    return runs


def days_covered_by_trips(trips: Iterable) -> set[date]:
    """Every date inside a detected trip, for keeping them out of the above."""
    covered: set[date] = set()
    for trip in trips:
        span = (trip.end_date - trip.start_date).days
        covered.update(trip.start_date + timedelta(days=n) for n in range(span + 1))
    return covered


def sample_across_day(assets: list, count: int = 8) -> list:
    """Spread the sample over the day's hours, not its busiest minutes.

    Taking the first N would describe one burst, which is the very thing a
    sample is meant to see past, so every hour gets one picture first (the
    busiest hours, when there are more hours than pictures to take). What is
    left goes where the day was spent: the hour with the most pictures still
    untaken. Handing it back to the earliest hours described a race day by the
    cat at home before leaving, and the day read as ordinary.
    """
    by_hour: dict[int, list] = collections.defaultdict(list)
    for asset in sorted(assets, key=lambda a: a.file_created_at):
        by_hour[capture_clock(asset).hour].append(asset)

    def take(hour: int) -> None:
        bucket = by_hour[hour]
        picked.append(bucket.pop(len(bucket) // 2))

    picked: list = []
    for hour in sorted(by_hour, key=lambda h: (-len(by_hour[h]), h))[:count]:
        take(hour)
    while len(picked) < count and any(by_hour.values()):
        take(max(by_hour, key=lambda h: (len(by_hour[h]), -h)))
    return sorted(picked, key=lambda a: a.file_created_at)


# Two places count as one if they are closer than this.
_SAME_PLACE_KM = 2.0
# A dominant place must hold this much of the day to define its window.
_DOMINANT_SHARE = 0.6
# A window has to be long enough to hold a memory. Without a floor, a dense
# burst in one place produced a 69-second window on a 12.6-hour day, and
# everything that day was about sat outside it.
_MIN_WINDOW = timedelta(minutes=30)
# And trimming has to actually remove something — this much clock time, and
# this much of the day. A ratio on its own read a race photographed from
# arrival to podium as "the day simply happened there" and returned nothing.
_MIN_TRIM = timedelta(minutes=45)
_MIN_TRIM_SHARE = 0.15

# And a window has to hold the day it is a window on. Clock time is the wrong
# measure of that: the track day below spends 2.3 hours of a 10.6-hour day in
# one place and that window still holds 92% of the day's pictures. What went
# wrong on a real catalogue was the other direction — a five-hour window on a
# 21-hour, 379-picture day held 24 of them, so the film was cut from 6% of the
# day and refused for want of material (#1067). Below this share a window is a
# detail of the day rather than the day, and the day's own run is the scope.
_MIN_WINDOW_SHARE = 0.5


def pictures_inside(window: tuple[datetime, datetime] | None, assets: list) -> int:
    """How many of a day's pictures a window holds; all of them when there is no window."""
    if window is None:
        return len(assets)
    start, end = window
    return sum(1 for asset in assets if start <= asset.file_created_at <= end)


def window_holds_enough(inside: int, of_the_day: int) -> bool:
    """Whether a window holding this many of a day's pictures is a film of that day."""
    return inside >= _MIN_WINDOW_SHARE * of_the_day


def window_that_holds_the_day(
    window: tuple[datetime, datetime] | None, assets: list
) -> tuple[datetime, datetime] | None:
    """A window worth recording, or nothing when it would hide the day.

    A window holding less than half the day's pictures is a detail of the day, not the event
    a film of it is cut from.
    """
    if window is None or not assets:
        return None
    return window if window_holds_enough(pictures_inside(window, assets), len(assets)) else None


def event_window(assets: list) -> tuple[datetime, datetime] | None:
    """The part of a day the event actually occupies, or None for all of it.

    Some days are an event; some days contain one. A track day put 92% of its
    photos in one place inside 2.3 hours of a 10.6-hour day — the rest is a cat
    on a balcony that morning, and the memory should start at the circuit. A
    wedding also put 83% in one place, but across all fifteen hours it ran, so
    there is nothing to trim.

    What separates them is whether trimming to the dominant place would remove
    a meaningful part of the day. Asking instead how much of the day the place
    takes up punished the days photographed best: a race covered from arrival
    to podium filled two thirds of its day and was given no window at all.
    """
    located = [
        (a.file_created_at, a.exif_info.latitude, a.exif_info.longitude)
        for a in assets
        if getattr(a, "exif_info", None)
        and getattr(a.exif_info, "latitude", None)
        and getattr(a.exif_info, "longitude", None)
    ]
    if len(located) < 4:
        return None

    located.sort()
    clusters: list[dict] = []
    for when, lat, lon in located:
        for cluster in clusters:
            if haversine_km(lat, lon, *cluster["at"]) < _SAME_PLACE_KM:
                cluster["n"] += 1
                cluster["last"] = when
                break
        else:
            clusters.append({"at": (lat, lon), "n": 1, "first": when, "last": when})

    biggest = max(clusters, key=operator.itemgetter("n"))
    if biggest["n"] / len(located) < _DOMINANT_SHARE:
        return None

    day_span = located[-1][0] - located[0][0]
    window_span = biggest["last"] - biggest["first"]
    trimmed = day_span - window_span
    if window_span < _MIN_WINDOW:
        return None
    if trimmed < _MIN_TRIM or trimmed < _MIN_TRIM_SHARE * day_span:
        return None

    return biggest["first"], biggest["last"]


def described_by(asset: Any, captions: Mapping[str, str] | None) -> str | None:
    """What was written about one picture: a prepared caption first, then the asset's own."""
    prepared = captions.get(getattr(asset, "id", "")) if captions else None
    return prepared or getattr(asset, "llm_description", None)
