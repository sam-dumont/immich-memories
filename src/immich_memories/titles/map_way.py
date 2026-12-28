"""The way that was really travelled, drawn on a trip's satellite maps in the colours of its pins."""

from __future__ import annotations

import hashlib
import math
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from typing import NamedTuple

import numpy as np
from numpy.typing import NDArray

from immich_memories.route_map.ink import Pixels, ribbon
from immich_memories.route_map.marks import point
from immich_memories.tracks.line import metres_between

from .map_colours import MapInk
from .map_look import ON_PAPER

Floats = NDArray[np.float64]
Place = tuple[float, float]
# Latitudes and longitudes to frame pixels.
ToPixels = Callable[[Floats, Floats], tuple[Floats, Floats]]

# Pixels of a frame 1080 on its short side.
_WIDTH = 9.5
# OpenCV places points to a sixteenth of a pixel, so that a line glides with the camera.
_FINE = 4


class Told(NamedTuple):
    """What a map says in figures: how far a share of the way is, and the totals at its end."""

    going: Callable[[float], str] | None = None
    totals: tuple[str, ...] = ()


@dataclass(frozen=True)
class MapWay:
    """What was recorded, as latitudes and longitudes; open between two recordings."""

    # WHY: a repr ends up in logs and tracebacks, and these say where a family was.
    lines: tuple[tuple[Floats, Floats], ...] = field(repr=False)

    @property
    def start(self) -> Place:
        latitudes, longitudes = self.lines[0]
        return float(latitudes[0]), float(longitudes[0])

    @property
    def corners(self) -> list[Place]:
        """Two places with the whole way between them."""
        latitudes = np.concatenate([line[0] for line in self.lines])
        longitudes = np.concatenate([line[1] for line in self.lines])
        return [
            (float(latitudes.min()), float(longitudes.min())),
            (float(latitudes.max()), float(longitudes.max())),
        ]

    @property
    def key(self) -> str:
        """Another way between the same two places is another map; no place can be read from it."""
        seen = hashlib.sha256()
        for line in self.lines:
            for numbers in line:
                seen.update(numbers.tobytes())
        return seen.hexdigest()[:12]

    @property
    def metres(self) -> float:
        """How long it is, without what is open between two recordings."""
        return sum(
            float(np.sum(metres_between(a[:-1], b[:-1], a[1:], b[1:]))) for a, b in self.lines
        )

    def reached(self, place: Place) -> float:
        """The share of the way after which it is nearest to a place."""
        squeeze = math.cos(math.radians(place[0]))
        gone, nearest, at = 0.0, math.inf, 0.0
        for latitudes, longitudes in self.lines:
            steps = np.hypot(np.diff(latitudes), np.diff(longitudes) * squeeze)
            along = gone + np.concatenate(([0.0], np.cumsum(steps)))
            off = np.hypot(latitudes - place[0], (longitudes - place[1]) * squeeze)
            if float(off.min()) < nearest:
                nearest, at = float(off.min()), float(along[off.argmin()])
            gone = float(along[-1])
        return at / gone if gone > 0 else 0.0

    def draw(
        self,
        frame: Pixels,
        to_pixels: ToPixels,
        share: float = 1.0,
        *,
        ink: MapInk = ON_PAPER,
    ) -> None:
        """This much of the way onto the frame, from its start."""
        shown = list(_first(share, [np.stack(to_pixels(*line), axis=1) for line in self.lines]))
        size = frame.shape[1], frame.shape[0]
        unit = min(size) / 1080
        runs = [run for points in shown for run in _in_sight(points, size)]
        if not runs:
            return
        for run in runs:
            points = run.astype(float) / 2**_FINE
            wide = np.full(len(points), _WIDTH * unit)
            ribbon(frame, points, wide, np.ones(len(points), bool), unit, ink)
        if share < 1:
            # It goes out where the way ends, on the place it has reached.
            point(frame, shown[-1][-1], unit, ink, min(1.0, (1 - share) / 0.04))


def _first(share: float, lines: Sequence[Floats]) -> Iterator[Floats]:
    """The lines up to this share of their length together; the last one ends in mid step."""
    steps = [np.hypot(*np.diff(points, axis=0).T) for points in lines]
    left = min(1.0, max(0.0, share)) * float(sum(step.sum() for step in steps))
    for points, step in zip(lines, steps, strict=True):
        if left <= 0:
            return
        along = np.concatenate(([0.0], np.cumsum(step)))
        if left >= along[-1]:
            yield points
        else:
            whole = points[along < left]
            end = [np.interp(left, along, points[:, axis]) for axis in (0, 1)]
            yield np.vstack((whole, end))
        left -= along[-1]


def _in_sight(points: Floats, size: tuple[int, int]) -> Iterator[NDArray[np.int32]]:
    """The stretches of a line near the frame, thinned to its pixels, as OpenCV takes them.

    WHY: a way of hundreds of kilometres seen from close by has pixels millions away, which
    OpenCV's numbers can't hold.
    """
    room = max(size)
    low, high = np.minimum(points[:-1], points[1:]), np.maximum(points[:-1], points[1:])
    near = np.all((high > -room) & (low < np.array(size) + room), axis=1)
    edges = np.flatnonzero(np.diff(np.concatenate(([False], near, [False])).astype(np.int8)))
    for start, stop in edges.reshape(-1, 2):
        run = points[start : stop + 1]
        # Several points in one pixel are one point; the ends always stay.
        pixel = np.floor(np.clip(run, -8 * room, 8 * room))
        kept = np.concatenate(([True], np.any(np.diff(pixel, axis=0) != 0, axis=1)))
        kept[-1] = True
        clipped = np.clip(run[kept], -8 * room, 8 * room)
        yield np.round(clipped * 2**_FINE).astype(np.int32)
