"""One person through a video, and where two such videos can meet.

A video is read a few times a second: who is on it, where, and their outline. The one it is about
is followed through it. Two videos meet where both people are in the same step, seen from the same
side, at a size and a place that both pictures can be brought to.

Every meeting has a worth, and the better one has more. Nothing here says how much is enough.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

import cv2
import numpy as np

__all__ = [
    "Meeting",
    "Place",
    "Somebody",
    "Walk",
    "followed",
    "meetings",
    "place_for",
    "step_shape",
]

# The outline of a step: the head at its top, all of them equally high.
_HIGH, _WIDE = 80, 64
# Samples around a moment that have to look alike as well: a step is a movement.
_AROUND = (-2, -1, 0, 1, 2)
# Nearer to the picture's edge than this, somebody is cut off there.
_EDGE = 0.012
# One picture is never shown larger than this, and one person never this much larger than the other.
_LARGEST, _SIZES_APART = 1.45, 1.5
# Two boxes that share more than this are of one body.
_ONE_BODY = 0.3
# Seconds somebody is in the whole picture before the first video's cut, and after the next one's at
# least: as long as the film shows that one.
_LEAD, _TAIL = 1.4, 1.6
# Seconds a video still has on the other side of the cut, for the change itself.
_GOES_ON, _WENT_BEFORE = 0.7, 0.3
# How far apart two meetings are, both videos taken together, in seconds.
_APART = 0.4
# The nose this far from the middle of the eyes, in widths of the face, is somebody seen from the side.
_SIDEWAYS = 0.4


@dataclass(frozen=True, slots=True, eq=False)
class Somebody:
    """One person on one picture. `box` is left, top, right, bottom in shares of it, `step` their
    outline as `step_shape` gives it, `looks` where the nose is between the eyes, from -0.5 on the
    left to 0.5 on the right: None without a face to see."""

    sure: float
    box: np.ndarray
    step: np.ndarray
    looks: float | None = None

    @property
    def high(self) -> float:
        return float(self.box[3] - self.box[1])

    @property
    def middle(self) -> np.ndarray:
        return (self.box[:2] + self.box[2:]) / 2

    @property
    def whole(self) -> bool:
        return bool(self.box.min() > _EDGE and self.box.max() < 1 - _EDGE)


@dataclass(frozen=True, slots=True)
class Walk:
    """The person a video is about, at every sample of it, None where they can't be seen. `beside`
    is how tall the tallest other one is, in heights of theirs, at the samples where there is one.
    """

    rate: float
    seen: tuple[Somebody | None, ...]
    beside: Mapping[int, float] = field(default_factory=dict)

    @property
    def seconds(self) -> float:
        return len(self.seen) / self.rate


@dataclass(frozen=True, slots=True, eq=False)
class Place:
    """How much larger both pictures are shown, and the spot of the screen both people are at."""

    zooms: tuple[float, float]
    spot: tuple[float, float]


@dataclass(frozen=True, slots=True, eq=False)
class Meeting:
    """`before` and `after` are seconds in the two videos."""

    worth: float
    before: float
    after: float
    place: Place


def step_shape(outline: np.ndarray, box: np.ndarray, aspect: float) -> np.ndarray:
    """An outline (above 0 inside) laid at one height. `aspect`: the picture's width over height."""
    left, top, right, bottom = box
    scale, side = _HIGH / (bottom - top), outline.shape[0]
    across = scale * aspect / side
    move = np.array(
        [
            [across, 0, _WIDE / 2 - (left + right) / 2 * scale * aspect],
            [0, scale / side, -top * scale],
        ]
    )
    laid = cv2.warpAffine(
        outline.astype(np.float32),
        move,
        (_WIDE, _HIGH),
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=-9.0,
    )
    return laid > 0


def followed(pictures: Sequence[Sequence[Somebody]], rate: float) -> Walk:
    """The one the video is about: from where somebody is largest, followed both ways."""
    sizes = [max((_area(one) for one in people), default=0.0) for people in pictures]
    if not any(sizes):
        return Walk(rate, (None,) * len(pictures))
    start = int(np.argmax(sizes))
    seen: list[Somebody | None] = [None] * len(pictures)
    first = seen[start] = max(pictures[start], key=_area)
    _follow(pictures, seen, first, range(start + 1, len(pictures)))
    _follow(pictures, seen, first, range(start - 1, -1, -1))
    beside = {
        index: max(others)
        for index, (one, people) in enumerate(zip(seen, pictures, strict=True))
        if one is not None and (others := _others(one, people))
    }
    return Walk(rate, tuple(seen), beside)


def _others(one: Somebody, people: Sequence[Somebody]) -> list[float]:
    """The heights of the others on a picture. One body found twice isn't somebody else."""
    apart = (other for other in people if _overlap(other.box, one.box) <= _ONE_BODY)
    return [other.high / one.high for other in apart if other is not one]


def _area(one: Somebody) -> float:
    sides = one.box[2:] - one.box[:2]
    return float(sides[0] * sides[1]) if one.sure > 0.6 else 0.0


def _follow(
    pictures: Sequence[Sequence[Somebody]],
    seen: list[Somebody | None],
    last: Somebody,
    way: Iterable[int],
) -> None:
    missing = 0
    for index in way:
        near = max(pictures[index], key=lambda one: _overlap(one.box, last.box), default=None)
        if near is not None and _overlap(near.box, last.box) > (_ONE_BODY if missing < 3 else 0.15):
            seen[index] = last = near
            missing = 0
            continue
        missing += 1
        if missing > 6:
            return


def _overlap(one: np.ndarray, other: np.ndarray) -> float:
    sides = np.minimum(one[2:], other[2:]) - np.maximum(one[:2], other[:2])
    both = float(np.maximum(0, sides).prod())
    return both / float((one[2:] - one[:2]).prod() + (other[2:] - other[:2]).prod() - both)


def meetings(before: Walk, after: Walk, least: float = 0.0, shows: float = 0.0) -> list[Meeting]:
    """Where the first video can cut into the second one, the best first: all that differ, of those
    worth `least`. `shows` is the seconds the film shows of the second one from there.

    All of them, because the film may have no room at the best ones. Somebody who walks evenly is as
    good at every step, and then rounding alone says which of them come first."""
    leaves = [n for n in _steps(before) if _stays(before, n, -_LEAD, 0.35)]
    leaves = [n for n in leaves if (len(before.seen) - n) / before.rate > _GOES_ON]
    comes = [n for n in _steps(after) if _stays(after, n, -0.2, max(_TAIL, shows))]
    comes = [n for n in comes if n / after.rate > _WENT_BEFORE]
    if not leaves or not comes:
        return []
    alike = _alike(before, leaves, after, comes)
    tried = (
        _met(before, one, after, other, float(alike[row, column]))
        for row, one in enumerate(leaves)
        for column, other in enumerate(comes)
        if alike[row, column] >= least
    )
    found = sorted(
        (met for met in tried if met is not None and met.worth >= least),
        key=lambda met: (-met.worth, met.before, met.after),
    )
    return _that_differ(found)


def _that_differ(found: list[Meeting]) -> list[Meeting]:
    """The meetings without those that are nearly the same as a better one."""
    kept: list[Meeting] = []
    left = np.arange(len(found))
    at = np.array([(met.before, met.after) for met in found]).reshape(-1, 2)
    while left.size:
        best = left[0]
        kept.append(found[best])
        left = left[np.abs(at[left] - at[best]).sum(axis=1) > _APART]
    return kept


def _met(before: Walk, one: int, after: Walk, other: int, alike: float) -> Meeting | None:
    first, second = before.seen[one], after.seen[other]
    if first is None or second is None:
        return None
    apart = abs(math.log(first.high / second.high))
    if apart >= math.log(_SIZES_APART):
        return None
    place = place_for(first, second)
    if place is None:
        return None
    worth = alike - 0.25 * apart - 0.3 * _turned(before, one, after, other)
    worth -= 0.2 * (max(place.zooms) - 1)
    return Meeting(worth, one / before.rate, other / after.rate, place)


def _steps(walk: Walk) -> list[int]:
    """The samples with somebody whole on them and on those around, and nobody of about their size
    or larger beside them: only one body is carried over, so another one would be gone at once."""
    whole = [
        one is not None and one.whole and walk.beside.get(n, 0.0) * _SIZES_APART < 1
        for n, one in enumerate(walk.seen)
    ]
    return [n for n in range(2, len(whole) - 2) if all(whole[n + k] for k in _AROUND)]


def _stays(walk: Walk, index: int, start: float, end: float) -> bool:
    """Whether all of them is in the picture from `start` to `end` seconds around a sample."""
    first = max(0, int(index + start * walk.rate))
    around = walk.seen[first : int(index + end * walk.rate) + 1]
    return sum(one is None or not one.whole for one in around) <= 0.1 * len(around)


def _alike(before: Walk, leaves: list[int], after: Walk, comes: list[int]) -> np.ndarray:
    """How much of the two outlines is one, over the samples around: 1 is the same step."""
    total = np.zeros((len(leaves), len(comes)), np.float32)
    for k in _AROUND:
        one, other = (_shapes(walk, rows, k) for walk, rows in ((before, leaves), (after, comes)))
        both = one @ other.T
        total += both / np.maximum(1, one.sum(1)[:, None] + other.sum(1)[None] - both)
    return total / len(_AROUND)


def _shapes(walk: Walk, rows: list[int], shift: int) -> np.ndarray:
    chosen = [walk.seen[n + shift] for n in rows]
    return np.stack([one.step.ravel() for one in chosen if one is not None]).astype(np.float32)


def _turned(before: Walk, one: int, after: Walk, other: int) -> float:
    """How differently the two are turned: 0 for the same side, 1 for the face and the back of the
    head, or for one looking left and the other right."""
    (front, looks), (next_front, next_looks) = _face(before, one), _face(after, other)
    # Without a face in one of them there is no left and right to compare.
    sideways = 0.0 if looks is None or next_looks is None else abs(looks - next_looks) / _SIDEWAYS
    return min(1.0, max(abs(front - next_front), sideways))


def _face(walk: Walk, index: int) -> tuple[float, float | None]:
    """How much of their face shows around a sample, 1 straight ahead and 0 from behind or from
    the side, and where it looks."""
    around = [one for one in walk.seen[max(0, index - 4) : index + 5] if one is not None]
    looks = [one.looks for one in around if one.looks is not None]
    if not looks:
        return 0.0, None
    front = sum(max(0.0, 1 - abs(look) / _SIDEWAYS) for look in looks) / len(around)
    return front, float(np.median(looks))


def place_for(first: Somebody, second: Somebody) -> Place | None:
    """The least enlargement of both pictures that brings both people to one spot at one size,
    with the screen still covered; None when there is none."""
    middle, best, least = (first.middle + second.middle) / 2, None, math.inf
    for zoom in np.arange(1.0, _LARGEST + 0.001, 0.01):
        other = zoom * first.high / second.high
        if not 1 <= other <= _LARGEST:
            continue
        low = np.maximum(1 - zoom * (1 - first.middle), 1 - other * (1 - second.middle))
        high = np.minimum(zoom * first.middle, other * second.middle)
        if np.any(low > high + 1e-9):
            continue
        spot = np.clip(middle, low, high)
        cost = max(zoom, other) + 0.3 * float(np.abs(spot - middle).sum())
        if cost < least:
            least = cost
            best = Place((float(zoom), float(other)), (float(spot[0]), float(spot[1])))
    return best
