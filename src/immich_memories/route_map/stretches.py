"""Where a route runs along roads of one surface, and what of that is worth showing.

A stretch counts when nearly all of it lies on roads the film has one word for, that go the same
way, and it is long enough to notice.
"""

from __future__ import annotations

import math
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import Self

import numpy as np

from immich_memories.route_map.plane import Plane
from immich_memories.route_map.roads import Road
from immich_memories.route_map.series import SAYS_NOTHING
from immich_memories.route_map.surfaces import BAR, WORDS, bits_of, score_of
from immich_memories.tracks.line import Floats, Line
from immich_memories.tracks.measuring import holes_in
from immich_memories.tracks.moving import moving_clock
from immich_memories.tracks.rules import SportFamily

__all__ = ["NEAR_M", "EVERY_M", "stretches", "surfaces_under", "Surfaced", "Surfaces"]

EVERY_M = 10.0
# As far from the middle of a road as a position may be, and as far from its direction (a sine).
NEAR_M, _ASTRAY = 9.0, 0.5
_SHORTEST_M = 300.0
# A gap this short, a crossing or a corner of another road, doesn't end a stretch.
_GAP_M = 60.0
_MOSTLY = 0.85


@dataclass(frozen=True)
class Surfaced:
    """What one word says of a part of the way: when somebody was on it, from moment to moment of
    the line's own clock, how much of the whole way that is, and its score."""

    word: str
    stretches: tuple[tuple[float, float], ...]
    share: float
    score: float


@dataclass(frozen=True, eq=False)
class Surfaces:
    """The surfaces along a way, a place every ten metres. It holds no position."""

    # When somebody came to each place, and when they left it.
    since: Floats
    until: Floats
    # The minutes of that on the move: standing on a surface says nothing about it.
    minutes: Floats
    # The film's word for the stretch each place is in, "" for none, and what its own surface is
    # worth, nothing in a gap.
    words: np.ndarray
    bits: Floats

    @classmethod
    def under(cls, lines: Sequence[Line], sport: SportFamily, roads: Sequence[Road]) -> Self:
        """`lines` are the way's pieces, in their order."""
        if not roads:
            nothing = np.empty(0)
            return cls(nothing, nothing, nothing, np.empty(0, object), nothing)
        plane = Plane.around(lines)
        drawn = [(road.surface, *plane.metres(road.latitudes, road.longitudes)) for road in roads]
        rows = [_read(line, sport, plane, drawn) for line in lines]
        return cls(*(np.concatenate(column) for column in zip(*rows, strict=True)))

    def worth_telling(self) -> list[Surfaced]:
        """What is worth it, the most first. The time on the move on all
        the surfaces that share a word counts together, at what they are worth on average."""
        found = []
        for word in sorted(set(self.words.tolist()) - {""}):
            on = np.flatnonzero(self.words == word)
            minutes = self.minutes[on]
            known = self.bits[on] > 0
            if not minutes[known].sum():
                continue
            bits = float(np.average(self.bits[on][known], weights=minutes[known]))
            score = score_of(bits, float(minutes.sum()))
            share = len(on) / len(self.words)
            # Rare ground is worth it wherever it is, any ground where a way is a mix of several.
            # What all of the way was on is no part of it.
            mixed = 2 * min(share, 1 - share) >= SAYS_NOTHING
            if not mixed and (score < BAR or share > 0.5):
                continue
            parts = np.split(on, np.flatnonzero(np.diff(on) > 1) + 1)
            stretches = tuple(
                (float(self.since[part[0]]), float(self.until[part[-1]])) for part in parts
            )
            found.append(Surfaced(word, stretches, share, score))
        return sorted(found, key=lambda surfaced: -surfaced.score)


def _read(
    line: Line, sport: SportFamily, plane: Plane, roads: Sequence[tuple[str, Floats, Floats]]
) -> tuple[Floats, Floats, Floats, np.ndarray, Floats]:
    """One piece of the way, a row for each column of `Surfaces`."""
    along = line.along()
    at = np.arange(0, float(along[-1]), EVERY_M)
    x, y = plane.metres(np.interp(at, along, line.latitudes), np.interp(at, along, line.longitudes))
    times = np.interp([*at, along[-1]], along, line.times)
    moving = np.interp(times, *moving_clock(line, sport))
    under = surfaces_under(x, y, roads)
    of_each = np.array([WORDS.get(surface, "") for surface in under], object)
    bits = np.array([bits_of(surface) if surface else 0.0 for surface in under])
    words = np.full(len(at), "", object)
    for word, first, after in stretches(of_each):
        # A part that wasn't recorded may have gone another way.
        if not _has_hole(line, times[first], times[after]):
            words[first:after] = word
    worth = np.where(of_each == words, bits, 0.0)
    return times[:-1], times[1:], np.diff(moving) / 60, words, worth


def surfaces_under(
    px: Floats,
    py: Floats,
    roads: Sequence[tuple[str, Floats, Floats]],
    *,
    unambiguous: bool = False,
) -> np.ndarray:
    """The surface of the nearest road at each place of a way, "" where there is none."""
    headings = np.arctan2(np.gradient(py), np.gradient(px)) if len(px) > 1 else np.zeros(len(px))
    nearest = np.full(len(px), NEAR_M)
    under = np.full(len(px), "", object)
    for surface, x, y in roads:
        around = _between(px, x) & _between(py, y)
        for corner in range(len(x) - 1) if around.any() else ():
            ends = slice(corner, corner + 2)
            close = np.flatnonzero(around & _between(px, x[ends]) & _between(py, y[ends]))
            away, heading = _from_segment(px[close], py[close], x[ends], y[ends])
            along = np.abs(np.sin(headings[close] - heading)) < _ASTRAY
            nearer = along & (away < nearest[close])
            if unambiguous:
                tied = along & np.isclose(away, nearest[close])
                under[close[tied & (under[close] != surface)]] = ""
                nearer &= ~tied
            nearest[close[nearer]] = away[nearer]
            under[close[nearer]] = surface
    return under


def _between(values: Floats, ends: Floats) -> np.ndarray:
    return (values > ends.min() - NEAR_M) & (values < ends.max() + NEAR_M)


def _from_segment(px: Floats, py: Floats, x: Floats, y: Floats) -> tuple[Floats, float]:
    """How far points are from a straight piece of road, and which way that goes."""
    across, up = float(x[1] - x[0]), float(y[1] - y[0])
    share = ((px - x[0]) * across + (py - y[0]) * up) / max(across**2 + up**2, 1e-9)
    share = np.clip(share, 0, 1)
    away = np.hypot(px - x[0] - share * across, py - y[0] - share * up)
    return away, math.atan2(up, across)


def stretches(words: np.ndarray) -> Iterator[tuple[str, int, int]]:
    """Every stretch long enough, with its word and its places, short gaps bridged."""
    for word in sorted(set(words.tolist()) - {""}):
        on = words == word
        places = np.flatnonzero(on)
        parts = np.split(places, np.flatnonzero(np.diff(places) > _GAP_M / EVERY_M) + 1)
        for first, last in ((int(part[0]), int(part[-1])) for part in parts):
            long_enough = (last - first) * EVERY_M >= _SHORTEST_M
            if long_enough and on[first : last + 1].mean() >= _MOSTLY:
                yield word, first, last + 1


def _has_hole(line: Line, since: float, until: float) -> bool:
    holes = np.flatnonzero(holes_in(line))
    return bool(((line.times[holes] < until) & (line.times[holes + 1] > since)).any())
