"""The parts of a way worth pointing out, found in the recording itself: the long climb, the long
descent, the fastest part and the greatest effort.

One measure for all of them, the one that says what a map is about (`series.py`): how far a part is
from what is usual on this very outing, and for how much of the way.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from immich_memories.route_map.climbs import Climb, piece_at
from immich_memories.route_map.course import Course
from immich_memories.route_map.series import SAYS_NOTHING, SENSORS, Measured, Series, measured_on
from immich_memories.tracks.line import Floats, Line
from immich_memories.tracks.measuring import Source, holes_in
from immich_memories.tracks.routes import RouteDay
from immich_memories.tracks.rules import SportFamily

__all__ = ["Highlight", "highlights_on"]

# A tenth and a ninetieth percentile this far apart tell something: a part is half of that away
# from the usual, to one side.
_APART = SAYS_NOTHING / 2
# A shorter part of the way is over before its words are read.
_LONG_ENOUGH = 0.12
# As many as there is time for while the marker rides.
_AT_MOST = 2
# Metres up or down that heights can be trusted for, and the slope down that makes anybody fast.
_LEAST_RISE_M, _ROLLS = 100.0, -0.01
# An effort is looked for in steps of so many seconds, or longer ones on a long day. What fills
# less than half of so many steps is a push on the pedals.
_STEP_S, _MOST_STEPS, _PUSH = 5.0, 1_440, 13
# The most of a part that may not have been recorded.
_MISSING = 0.1
# Read the gradient over about 200 m. Long rides have fewer heights per kilometre.
_EITHER_SIDE_M, _EITHER_SIDE_POINTS = 100.0, 4
# A one-percent rise reads as uphill. The same ceiling applies to a whole climb.
_UPHILL, _STEEPEST = 0.01, 0.5


@dataclass(frozen=True)
class Highlight:
    """A part of the way, from metre to metre, and what it is a highlight of."""

    what: Measured
    since: float
    until: float
    # How far it is from the usual, over how much of the way.
    score: float
    # What it was like: how steep, up or down, or the mean of what was measured.
    mean: float
    # What the climb is called, where that is sure.
    name: str = ""
    kind: str = ""
    top: float = 0.0
    links: int = 0

    @property
    def metres(self) -> float:
        return self.until - self.since

    @property
    def notable(self) -> bool:
        """A confirmed climb, pass or peak, or the substantial climb at the finish."""
        return self.kind in {"mountain", "pass", "climb", "finish"} or (
            self.kind == "road" and self.links > 0
        )

    def grade(self, course: Course, metre: float) -> float | None:
        """The slope near the marker, only while climbing this part of the way."""
        if self.what is not Measured.HEIGHT or not 0 < self.mean <= _STEEPEST:
            return None
        if course.altitudes is None or not self.since <= metre < self.until:
            return None
        piece = piece_at(course, metre)
        along = course.along[piece]
        radius = max(_EITHER_SIDE_M, _EITHER_SIDE_POINTS * (along[1] - along[0]))
        first, last = max(self.since, metre - radius), min(self.until, metre + radius)
        if any(end > first and start < last for start, end in course.height_gaps):
            return None
        inside = (along >= first) & (along <= last)
        return _gradient(along[inside], course.altitudes[piece][inside])


def _gradient(along: Floats, heights: Floats) -> float | None:
    # Pair readings half a window apart. One bad reading cannot set the grade.
    half = len(along) // 2
    if half < 2:
        return None
    slope = float(np.median((heights[half:] - heights[:-half]) / (along[half:] - along[:-half])))
    if not _UPHILL <= slope <= _STEEPEST:
        return None
    # If the heights wander more than the way rises, the sensor is telling us very little.
    spread = np.ptp(np.percentile(heights - slope * along, [10, 90]))
    return slope if spread < slope * np.ptp(along) else None


def highlights_on(day: RouteDay, course: Course, named: Sequence[Climb] = ()) -> list[Highlight]:
    """The best parts of a day. None where its length is in doubt. A climb with a name goes before
    one without."""
    if day.length_by is Source.DOUBTFUL or not course.length:
        return []
    lines = [piece.line for piece in day.pieces]
    parts = [
        part
        for series in measured_on(course, lines, sure_length=True)
        # An effort is found by its time (`_effort_on`).
        if series.changes >= SAYS_NOTHING and series.what not in SENSORS.values()
        for part in _parts_of(series)
    ]
    line = Line.joined(lines)
    missing = np.append(0.0, np.cumsum(line.steps() * holes_in(line)))
    at = np.interp(line.times, course.times, course.along)

    def is_known(part: Highlight) -> bool:
        gone = np.ptp(np.interp((part.since, part.until), at, missing))
        return bool(gone <= _MISSING * part.metres)

    # Keep the hardest ascent first. Give the next slot to a well-known climb if there is one.
    if day.sport is SportFamily.SKI:
        named = ()
    by_effort = sorted(
        named, key=lambda climb: (climb.kind == "finish", _named(climb).score), reverse=True
    )
    climbs = by_effort[:1] + sorted(by_effort[1:], key=lambda climb: climb.links, reverse=True)
    parts = [part for part in parts if _is_sure(part, day.sport, course)]
    ranked = [
        *map(_named, climbs),
        *sorted(parts, key=lambda part: -part.score),
    ]
    # The greatest effort comes next to the best part, unless it was that.
    after = max(1, len(climbs))
    ranked[after:after] = _effort_on(course)
    return _best_of(filter(is_known, ranked))


def _named(climb: Climb) -> Highlight:
    """The harder one is the longer and the steeper."""
    steep = climb.rise / (climb.until - climb.since)
    score = climb.rise * steep
    return Highlight(
        Measured.HEIGHT,
        climb.since,
        climb.until,
        score,
        steep,
        climb.name,
        climb.kind,
        climb.top,
        climb.links,
    )


def _effort_on(course: Course) -> list[Highlight]:
    """The part that was the furthest above the rest for its time, however long it took: a minute
    has to be much harder than an hour to stand out as much."""
    sensor = next((name for name in SENSORS if name in course.sensed), None)
    if sensor is None:
        return []
    came_to, seconds = course.sensed[sensor]
    many = min(_MOST_STEPS, int(seconds[-1] / _STEP_S))
    if many < 2 * _PUSH:
        return []
    clock = np.linspace(0.0, float(seconds[-1]), many + 1)
    # The first place where so many seconds are over: a stop takes none.
    total = np.interp(clock, seconds, came_to)
    each = np.diff(total) / (clock[1] - clock[0])
    usual = float(np.median(each))
    around = sliding_window_view(np.pad(each, _PUSH // 2, mode="edge"), _PUSH)
    kept_up = np.append(0.0, np.cumsum(np.median(around, axis=1) * (clock[1] - clock[0])))
    since, until = np.triu_indices(many + 1, _PUSH // 2 + 1)
    took = clock[until] - clock[since]
    means = (kept_up[until] - kept_up[since]) / took
    stands_out = (means - usual) * np.sqrt(took)
    stands_out[took > (1 - SAYS_NOTHING) * clock[-1]] = 0.0
    best = int(np.argmax(stands_out))
    if usual <= 0 or means[best] < (1 + SAYS_NOTHING) * usual:
        return []
    first, last = (
        float(np.interp(clock[ends[best]], seconds, course.along)) for ends in (since, until)
    )
    score = (means[best] / usual - 1) * float(took[best]) / float(clock[-1])
    return [Highlight(SENSORS[sensor], first, last, score, float(means[best]))]


def _is_sure(part: Highlight, sport: SportFamily, course: Course) -> bool:
    if part.what is Measured.HEIGHT:
        # Up a slope on skis is a lift.
        lifted = sport is SportFamily.SKI and part.mean > 0
        return not lifted and abs(part.mean) * part.metres >= _LEAST_RISE_M
    if part.what is Measured.SPEED:
        # Slow climbing looks like standing, so nobody knows how fast a walk was.
        return sport is not SportFamily.FOOT and course.slope(part.since, part.until) >= _ROLLS
    return True


def _best_of(parts: Iterable[Highlight]) -> list[Highlight]:
    """The first of these that lie clear of each other, in the order they come."""
    kept: list[Highlight] = []
    for part in parts:
        if any(
            (part.until > other.since and part.since < other.until)
            # Up the same hill again.
            or (part.name and part.name == other.name)
            for other in kept
        ):
            continue
        kept.append(part)
    # A named pass halfway round a long day is still a pass. Limit ordinary
    # comparisons (fastest stretch, hardest effort, road names) as before.
    chosen = [part for part in kept if part.notable]
    for part in kept:
        if len(chosen) >= _AT_MOST:
            break
        if part not in chosen:
            chosen.append(part)
    return sorted(chosen, key=lambda part: part.since)


def _parts_of(series: Series) -> Iterator[Highlight]:
    """The best part up and the best one down, or the best of an effort: slow or easy is none."""
    for way in (1.0,) if series.from_nothing else (1.0, -1.0):
        over = way * series.apart - _APART
        if (best := _best(over)) is None:
            continue
        first, last = best
        # What is hardly there is no highlight, however long it goes on.
        much = float(over[first : last + 1].mean()) >= _APART
        # Nor is what nearly all of the way was.
        if not much or not _LONG_ENOUGH <= (last - first) / len(over) <= 1 - SAYS_NOTHING:
            continue
        since, until = float(series.along[first]), float(series.along[last])
        values = series.values[first : last + 1]
        rise = float(values[-1] - values[0]) / (until - since)
        yield Highlight(
            series.what,
            since,
            until,
            float(over[first : last + 1].sum()) / len(over),
            float(values.mean()) if series.from_nothing else rise,
        )


def _best(over: Floats) -> tuple[int, int] | None:
    """The first and the last place of the part that has the most over nothing, None when no place
    has any. A dip on the way up belongs to a climb that goes on after it."""
    best, most, so_far, starts = None, 0.0, 0.0, 0
    for at, value in enumerate(over.tolist()):
        if so_far <= 0:
            so_far, starts = 0.0, at
        so_far += value
        if so_far > most:
            best, most = (starts, at), so_far
    return best
