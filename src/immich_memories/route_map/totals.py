"""What a map says of an outing, in the film's language: up to three figures that suit the way
somebody travelled, and what changes as the point goes, with its graph.

A number in doubt isn't said: a wrong one is worse than none.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterator, Sequence
from dataclasses import replace
from functools import partial
from typing import NamedTuple

import numpy as np
from babel.numbers import format_percent
from babel.units import format_compound_unit, format_unit

from immich_memories.i18n import film_babel_locale, film_text, film_text_n, film_texts
from immich_memories.route_map.block import Graph, Row
from immich_memories.route_map.buckets import Buckets
from immich_memories.route_map.climbs import Climb
from immich_memories.route_map.course import Course
from immich_memories.route_map.grounds import Mark
from immich_memories.route_map.highlights import Highlight, highlights_on
from immich_memories.route_map.series import SAYS_NOTHING, SENSORS, Measured, Series, measured_on
from immich_memories.route_map.splits import Gone, Split, shades_of, splits_of
from immich_memories.tracks.climbing import climb_of, highest_of
from immich_memories.tracks.line import Line
from immich_memories.tracks.measuring import Source
from immich_memories.tracks.moving import moving_seconds, top_speed
from immich_memories.tracks.power import mean_of, mean_power
from immich_memories.tracks.routes import RouteDay
from immich_memories.tracks.rules import SportFamily

__all__ = [
    "Ground",
    "height_text",
    "parts_of",
    "rows_of",
    "surface_of",
    "told_of_a_trip",
    "trip_totals",
]

# A shorter time than this is told to the second.
_TO_THE_MINUTE = 600.0
# Under it, whole kilometres are too coarse.
_SMALL_KM = 10.0
# Beside the distance: three figures are the most anybody reads.
_OTHERS = 2
# Less than this for a metre of way isn't uphill for anybody, and less than this in all is no height.
_UPHILL, _HIGH_M = 0.005, 100.0
# Somebody came to a speed worth telling when it is so many times their average.
_FAST = 2.5
_ON_FOOT = {SportFamily.FOOT, SportFamily.RUN}


class Ground(NamedTuple):
    """How much of the way was on a surface, as a share of it, and where."""

    word: str
    share: float
    marks: Sequence[Mark]


class _Figure(NamedTuple):
    words: str
    # What was measured along the way that it is a figure of.
    of: Measured | None = None


def rows_of(
    day: RouteDay,
    course: Course,
    locale: str,
    grounds: Sequence[Ground] = (),
    seed: int = 0,
    *,
    continuous: bool = False,
) -> list[Row]:
    """What a map says of an outing: the distance, and below it what says the most of this one,
    each beside what changes along the way. As the point goes these are how far it has come, and
    a graph with the figure where it is. A rare ground is told first, and has the way to itself."""
    lines = [piece.line.on_land() for piece in day.pieces]
    sure = day.length_by is not Source.DOUBTFUL
    gone = Gone.of(day, course)
    rows = [Row(_come(gone, locale), _distance(day, locale))] if sure else []
    line = Line.joined(lines)
    found = list(_figures(day, line, locale))
    rows += [_ground_row(ground, day, course, locale) for ground in grounds[:_OTHERS]]
    left = _OTHERS - len(grounds[:_OTHERS])
    effort = day.sport in {SportFamily.RIDE, SportFamily.RUN}
    always = Measured.SPEED if day.sport in {*_ON_FOOT, SportFamily.RIDE} else None
    measured = measured_on(course, lines, sure_length=sure, always=always, effort=effort)
    for number, series in enumerate(measured[:left] if grounds else measured):
        own = _own_of(series.what, found, line, locale) if left else None
        if own is not None:
            left -= 1
            found = [figure for figure in found if figure != own]
        at = _near_marker(series, course, live=continuous and effort)
        going = _going(series.what, at, day.sport, locale)
        # A map that returns between shots can stop mid-split. Keep tracing the speed at the marker.
        splits = (
            splits_of(series, course, gone, seed)
            if series.what is Measured.SPEED and not continuous
            else []
        )
        if splits:
            going = _going(series.what, partial(_in_its, splits), day.sport, locale)
        first = not number and not grounds
        buckets = _shades(series, splits) if first else None
        rows.append(Row(going, own.words if own else "", _graph_of(series, buckets, splits, line)))
    return _with_the_rest(rows, [figure.words for figure in found[:left]])


def _shades(series: Series, splits: list[Split]) -> Buckets | None:
    """What says the most is what the way is drawn by, if it is something somebody did."""
    if not series.from_nothing or series.changes < SAYS_NOTHING:
        return None
    return shades_of(splits, series) if splits else Buckets.of(series)


def _ground_row(ground: Ground, day: RouteDay, course: Course, locale: str) -> Row:
    def so_far(metre: float) -> str:
        gone = sum(max(0.0, min(mark.until, metre) - mark.since) for mark in ground.marks)
        share = min(gone / course.length, ground.share)
        return (surface_of(day, ground.word, share, locale) or "") if gone else ""

    total = surface_of(day, ground.word, ground.share, locale) or ""
    return Row(so_far, total, ground=ground.marks)


def parts_of(
    day: RouteDay, course: Course, locale: str, at_most: int, named: Sequence[Climb] = ()
) -> list[tuple[Highlight, str]]:
    """The parts of the way most worth pointing out, and what is said of each: what it was, how
    long, and how steep, fast or hard."""
    gone = Gone.of(day, course)
    best = highlights_on(day, course, named)
    # A name comes before a score: the two are not of one kind.
    best = sorted(best, key=lambda part: (part.kind != "finish", not part.name, -part.score))[
        :at_most
    ]
    return [(part, " · ".join(_words(part, day, gone, course, locale))) for part in best]


def _ascent_label(part: Highlight, locale: str) -> str:
    if part.kind == "road":
        return film_text("part.road", locale, name=part.name)
    if part.kind == "mountain":
        return f"{part.name} ({height_text(part.top, locale)})"
    return part.name or film_text("part.climb" if part.mean > 0 else "part.descent", locale)


def _words(
    part: Highlight, day: RouteDay, gone: Gone, course: Course, locale: str
) -> Iterator[str]:
    took = _lasted(course.seconds(part.since, part.until), locale)
    if part.what in SENSORS.values():
        # How long somebody kept it up says more than how far they came.
        yield film_text("part.power", locale)
        yield took
        yield _told(part.what, part.mean, day.sport, locale)
        return
    far = _length((gone.at(part.until) - gone.at(part.since)) / 1000, locale)
    if part.what is Measured.HEIGHT:
        yield _ascent_label(part, locale)
        yield far
        if abs(part.mean) <= 0.5:
            steep = format_percent(abs(part.mean), "#,##0%", locale=film_babel_locale(locale))
            yield _spaced(steep)
        # Nobody asks how long the way down took.
        if part.mean > 0:
            yield took
    else:
        yield film_text(f"part.{part.what.value}", locale)
        yield far
        yield _told(part.what, part.mean, day.sport, locale)


def _lasted(seconds: float, locale: str) -> str:
    """To the second when it is short."""
    if seconds >= _TO_THE_MINUTE:
        return _time(seconds, locale)
    minutes, left = divmod(round(seconds), 60)
    if not minutes:
        return _unit(left, "duration-second", "#,##0", locale)
    return f"{minutes}:{left:02} min"


def _own_of(what: Measured, found: Sequence[_Figure], line: Line, locale: str) -> _Figure | None:
    """The figure of the whole way that belongs to a graph. Of heights there is always one: how
    high it came is true however somebody got there."""
    own = next((figure for figure in found if figure.of is what), None)
    return own or (_highest(line, locale) if what is Measured.HEIGHT else None)


def _with_the_rest(rows: Sequence[Row], words: list[str]) -> list[Row]:
    """The figures that have no graph: in the place of a graph without a figure of its own, or
    below."""
    left = words.copy()
    placed = [
        row if row.total or not left else replace(row, total=left.pop(0), stays=False)
        for row in rows
    ]
    return [*placed, *(Row(total=each) for each in left)]


def _come(gone: Gone, locale: str) -> Callable[[float], str]:
    """How far the point has come, out of the length the day has in the end."""

    def far(metre: float) -> str:
        # Kilometres that are over: a rounded one would be more than the whole way in the end.
        return _unit(math.floor(gone.at(metre) / 1000), "length-kilometer", "#,##0", locale)

    return far


def _graph_of(
    series: Series, buckets: Buckets | None, splits: Sequence[Split], line: Line
) -> Graph:
    """An effort that hardly changed says more by the zones it was in, when the device knew them."""
    graph = Graph.of(series, buckets, splits)
    zones = line.zones
    if zones is None or SENSORS[zones.of] is not series.what or series.changes >= SAYS_NOTHING:
        return graph
    return replace(graph, zones=[each / sum(zones.seconds) for each in zones.seconds])


def _near_marker(series: Series, course: Course, *, live: bool) -> Callable[[float], float]:
    """The graph may span an entire stage. Don't average a short climb with its approach."""
    if not live or series.what is Measured.HEIGHT or course.length <= 8_000:
        return series.at
    sensor = next((name for name, what in SENSORS.items() if what is series.what), None)
    measure = partial(course.mean, sensor) if sensor else course.speed

    def nearby(metre: float) -> float:
        value = measure(max(0.0, metre - 100), min(course.length, metre + 100))
        if not math.isfinite(value) or (not sensor and not value):
            return series.at(metre)
        return value

    return nearby


def _in_its(splits: Sequence[Split], metre: float) -> float:
    """The mean of the part a place is in."""
    return next((split.mean for split in splits if metre < split.until), splits[-1].mean)


def _going(
    what: Measured, at: Callable[[float], float], kind: SportFamily, locale: str
) -> Callable[[float], str]:
    """The figure of a measure where the point is. On foot a speed is the minutes a kilometre
    takes."""

    def said(metre: float) -> str:
        return _told(what, at(metre), kind, locale)

    return said


def _told(what: Measured, value: float, kind: SportFamily, locale: str) -> str:
    if what is Measured.HEIGHT:
        return height_text(round(value, -1), locale)
    if what is Measured.POWER:
        return _watts(5 * round(value / 5), locale)
    if what is Measured.HEART:
        return _beats(value)
    return _pace(value * 3.6, 5) if kind in _ON_FOOT else _speed(value * 3.6, locale)


def _figures(day: RouteDay, line: Line, locale: str) -> Iterator[_Figure]:
    """All there is to say of an outing, what says the most first. How fast it was goes before how
    high it went: that is a figure on the flat too."""
    kind = day.sport
    speeds = list(_speeds(day, line, locale)) if day.length_by is not Source.DOUBTFUL else []
    yield from speeds[:1]
    # To ten metres: neither a sensor nor a map knows it any better.
    if kind is SportFamily.SKI:
        # Downhill: a lift is no climb.
        if down := round(climb_of(line.turned_over()) or 0.0, -1):
            yield _Figure("−" + height_text(down, locale), Measured.HEIGHT)
    elif kind is not SportFamily.OTHER:
        if (climb := round(day.climb or 0.0, -1)) >= max(1.0, _UPHILL * day.metres):
            yield _Figure("+" + height_text(climb, locale), Measured.HEIGHT)
        if kind is SportFamily.FOOT and _is_hilly(line) and (high := _highest(line, locale)):
            yield high
    if (watts := mean_power(line)) is not None:
        yield _Figure(_average(_watts(watts, locale), locale), Measured.POWER)
    if (beats := mean_of(line, "hearts")) is not None:
        yield _Figure(_average(_beats(beats), locale), Measured.HEART)
    yield from speeds[1:]


def _is_hilly(line: Line) -> bool:
    known = line.altitudes[np.isfinite(line.altitudes)]
    return bool(len(known) and np.ptp(known) >= _HIGH_M)


def _highest(line: Line, locale: str) -> _Figure | None:
    if (high := highest_of(line)) is None:
        return None
    height = height_text(round(high, -1), locale)
    return _Figure(film_text("figure.highest", locale, height=height), Measured.HEIGHT)


def _speeds(day: RouteDay, line: Line, locale: str) -> Iterator[_Figure]:
    """How fast it was, and how long a run took: from the same positions as the length, and so
    told only where that is. The average first, or the top when it was far from it."""
    kind = day.sport
    moving = moving_seconds(line, kind, day.timer)
    kmh = day.metres / moving * 3.6 if moving else 0.0
    if kind in _ON_FOOT:
        # What a run is told by, whatever it was. Nobody can time a walk.
        if moving and kind is SportFamily.RUN:
            yield _Figure(_pace(kmh), Measured.SPEED)
            yield _Figure(_time(moving, locale))
        return
    told = [_average(_speed(kmh, locale), locale)] if moving else []
    if (top := top_speed(line)) is not None:
        fast = film_text("figure.top_speed", locale, speed=_speed(top * 3.6, locale))
        told.insert(0 if top * 3.6 >= _FAST * kmh else len(told), fast)
    yield from (_Figure(words, Measured.SPEED) for words in told)


def trip_totals(metres: float, days: int, climb: float | None, locale: str) -> tuple[str, ...]:
    """What a trip comes to: how far, in how many days, and how much of it was up."""
    far = _unit(metres / 1000, "length-kilometer", "#,##0", locale)
    lasted = film_text_n("trip.days", days, locale) if days > 1 else None
    up = round(climb or 0.0, -1)
    return tuple(filter(None, (far, lasted, "+" + height_text(up, locale) if up else None)))


def told_of_a_trip(metres: float, locale: str) -> Callable[[float], str]:
    """How far a trip has come, for a share of its way."""
    return lambda share: _unit(metres * share / 1000, "length-kilometer", "#,##0", locale)


def _distance(day: RouteDay, locale: str) -> str:
    """To a tenth when the device measured it itself."""
    shape = "#,##0.0" if day.length_by is Source.DEVICE else "#,##0"
    return _unit(day.metres / 1000, "length-kilometer", shape, locale)


def surface_of(day: RouteDay, word: str, share: float, locale: str) -> str | None:
    """How much of the way was on a surface: this share of it. Nothing in a language that has no
    word for it."""
    if day.length_by is Source.DOUBTFUL:
        return None
    key = f"surface.{word}"
    if key not in film_texts(locale):
        return None
    # Of the day's own length: every step of a shaky line adds up to a little too much.
    return film_text(key, locale, distance=_length(share * day.metres / 1000, locale))


def _length(kilometres: float, locale: str) -> str:
    """How long a part of the way is."""
    shape = "#,##0.0" if kilometres < _SMALL_KM else "#,##0"
    return _unit(kilometres, "length-kilometer", shape, locale)


def height_text(metres: float, locale: str) -> str:
    return _unit(metres, "length-meter", "#,##0", locale)


def _time(seconds: float, locale: str) -> str:
    hours, minutes = divmod(round(seconds / 60), 60)
    parts = [(hours, "duration-hour"), (minutes, "duration-minute")]
    return " ".join(_unit(count, unit, "#,##0", locale) for count, unit in parts if count)


def _speed(kmh: float, locale: str) -> str:
    said = format_compound_unit(
        kmh, "length-kilometer", denominator_unit="duration-hour",
        length="short", format="#,##0", locale=film_babel_locale(locale),
    )  # fmt: skip
    return _spaced(said or "")


def _watts(power: float, locale: str) -> str:
    return _unit(power, "power-watt", "#,##0", locale)


def _beats(rate: float) -> str:
    # Every language writes it like this on a watch.
    return f"{rate:.0f} bpm"


def _average(figure: str, locale: str) -> str:
    return film_text("figure.average_speed", locale, speed=figure)


def _pace(kmh: float, step: int = 1) -> str:
    """Minutes and seconds for a kilometre."""
    seconds = round(3600 / max(kmh, 1.0) / step) * step
    return f"{seconds // 60}:{seconds % 60:02} min/km"


def _unit(value: float, unit: str, shape: str, locale: str) -> str:
    return _spaced(
        format_unit(value, unit, "short", format=shape, locale=film_babel_locale(locale))
    )


def _spaced(said: str) -> str:
    # Narrow spaces have no glyph in some title fonts.
    return said.replace("\u202f", " ").replace("\xa0", " ")
