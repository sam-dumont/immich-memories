"""What a map says of an outing, in the film's language: up to three figures that suit the way
somebody travelled, and one that goes with the point.

A number in doubt isn't said: a wrong one is worse than none.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterator
from typing import NamedTuple

import numpy as np
from babel.units import format_compound_unit, format_unit

from immich_memories.i18n import film_babel_locale, film_text, film_text_n, film_texts
from immich_memories.route_map.course import Course
from immich_memories.tracks.climbing import climb_of, highest_of
from immich_memories.tracks.line import Line
from immich_memories.tracks.measuring import Source
from immich_memories.tracks.moving import moving_seconds, top_speed
from immich_memories.tracks.routes import RouteDay
from immich_memories.tracks.rules import SportFamily

__all__ = ["surface_of", "told_of_a_trip", "told_on_the_way", "totals_of", "trip_totals"]

# Under it, whole kilometres are too coarse.
_SMALL_KM = 10.0
# Beside the distance: three figures are the most anybody reads.
_OTHERS = 2
# What an ordinary outing has. A figure stands out by how many times that it is, and says
# nothing under a part of it.
_USUAL_SPEED = {SportFamily.RIDE: 22.0, SportFamily.RUN: 10.0}
_USUAL_TOP = {SportFamily.RIDE: 45.0, SportFamily.SKI: 45.0}
_USUAL_CLIMB = {
    SportFamily.RIDE: 0.010, SportFamily.RUN: 0.012, SportFamily.FOOT: 0.025, SportFamily.SKI: 0.05,
}  # fmt: skip
_USUAL_HIGHEST_M, _USUAL_RUN_S, _USUAL_DOWN_M = 2_000.0, 5_400.0, 800.0
_SAYS_NOTHING = 0.4
# No faster than this at any time is a walk, whatever the file calls it.
_WALKS_KMH = 8.0
# A walk's heights are worth following when they change this much.
_HILLY_M = 300.0


class _Figure(NamedTuple):
    stands_out: float
    words: str


def totals_of(day: RouteDay, locale: str, surface: str | None = None) -> tuple[str, ...]:
    """The lines a map stands still with: the distance, and below it what says the most of this
    outing: the surface worth showing, and the figures of its kind that stand out."""
    line = Line.joined([piece.line for piece in day.pieces])
    found = [figure for figure in _figures(day, line, locale) if figure.stands_out > _SAYS_NOTHING]
    found.sort(key=lambda figure: -figure.stands_out)
    others = [*([surface] if surface else []), *(figure.words for figure in found)][:_OTHERS]
    length = None if day.length_by is Source.DOUBTFUL else _distance(day, locale)
    return tuple(filter(None, (length, *others)))


def _figures(day: RouteDay, line: Line, locale: str) -> Iterator[_Figure]:
    kind = _kind_of(day, line)
    if kind in {SportFamily.MOTOR, SportFamily.OTHER}:
        return
    moving = moving_seconds(line, kind, day.timer)
    if moving and day.length_by is not Source.DOUBTFUL and kind in _USUAL_SPEED:
        kmh = day.metres / moving * 3.6
        if kind is SportFamily.RUN:
            # What a run is told by, whatever it was.
            yield _Figure(math.inf, _pace(kmh))
        else:
            words = film_text("figure.average_speed", locale, speed=_speed(kmh, locale))
            yield _Figure(kmh / _USUAL_SPEED[kind], words)
    if moving and kind is SportFamily.RUN:
        yield _Figure(moving / _USUAL_RUN_S, _time(moving, locale))
    if kind in _USUAL_TOP and (top := top_speed(line)) is not None:
        words = film_text("figure.top_speed", locale, speed=_speed(top * 3.6, locale))
        yield _Figure(top * 3.6 / _USUAL_TOP[kind], words)
    # To ten metres: neither a sensor nor a map knows it any better. On the flat that is nothing.
    if climb := round(day.climb or 0.0, -1):
        yield _Figure(climb / day.metres / _USUAL_CLIMB[kind], "+" + _height(climb, locale))
    if kind is SportFamily.SKI and (down := round(climb_of(line.turned_over()) or 0.0, -1)):
        yield _Figure(down / _USUAL_DOWN_M, "−" + _height(down, locale))
    if kind is SportFamily.FOOT and (high := highest_of(line)) is not None:
        words = film_text("figure.highest", locale, height=_height(round(high, -1), locale))
        yield _Figure(high / _USUAL_HIGHEST_M, words)


def _kind_of(day: RouteDay, line: Line) -> SportFamily:
    """What the file says it was. Where it says nothing, only a walk can be told by its speed: a
    slow car, a boat and a bicycle look the same."""
    if day.sport is not SportFamily.OTHER:
        return day.sport
    top = top_speed(line)
    return SportFamily.FOOT if top is not None and top * 3.6 < _WALKS_KMH else SportFamily.OTHER


def told_on_the_way(day: RouteDay, course: Course, locale: str) -> Callable[[float, float], str]:
    """The one figure that goes with the point, for the part of the way from metre to metre: how
    fast it goes, how high it is, or how far it has come."""
    line = Line.joined([piece.line for piece in day.pieces])
    kind = _kind_of(day, line)

    def far(_: float, until: float) -> str:
        share = until / course.length if course.length else 0.0
        return _unit(day.metres * share / 1000, "length-kilometer", "#,##0", locale)

    def fast(since: float, until: float) -> str:
        kmh = course.speed(since, until) * 3.6
        return _pace(kmh, 5) if kind is SportFamily.RUN else _speed(kmh, locale)

    def high(_: float, until: float) -> str:
        assert course.altitudes is not None
        metres = float(np.interp(until, course.along, course.altitudes))
        return _height(round(metres, -1), locale)

    if kind in {SportFamily.RIDE, SportFamily.RUN, SportFamily.SKI}:
        return fast
    if (
        kind is SportFamily.FOOT
        and course.altitudes is not None
        and np.ptp(course.altitudes) > _HILLY_M
    ):
        return high
    return far


def trip_totals(metres: float, days: int, locale: str) -> tuple[str, ...]:
    """What a trip comes to: how far, and in how many days."""
    far = _unit(metres / 1000, "length-kilometer", "#,##0", locale)
    return (far, film_text_n("trip.days", days, locale)) if days > 1 else (far,)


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
    kilometres = share * day.metres / 1000
    shape = "#,##0.0" if kilometres < _SMALL_KM else "#,##0"
    return film_text(key, locale, distance=_unit(kilometres, "length-kilometer", shape, locale))


def _height(metres: float, locale: str) -> str:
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
