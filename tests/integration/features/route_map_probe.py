"""Find a route in a finished film by its pixels alone: its line, and the pictures along it."""

from __future__ import annotations

import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import permutations
from pathlib import Path

import cv2
import numpy as np
from numpy.typing import NDArray

from immich_memories.route_map.colours import PALETTE
from tests.integration.features.film_slice import COLOURS

FPS = 10
WIDTH, HEIGHT = 1280, 720
Position = tuple[float, float]
Frame = NDArray[np.uint8]

_NEAR_PX = 6.0
# A small picture is wider than this, a line never is.
_LINE_PX = 13


@dataclass(frozen=True, slots=True)
class DrawnRoute:
    """The course of a recording laid over the line found in one frame."""

    # The share of the course that has line under it, and of the line that is on the course.
    course: float
    line: float
    scale: float
    corner: NDArray[np.float64]

    @property
    def is_the_course(self) -> bool:
        # Small pictures and the marker hide a little of the line.
        return self.course > 0.85 and self.line > 0.9

    def place_of(self, position: Position, course: Sequence[Position]) -> NDArray[np.float64]:
        return _flat([position], course)[0] * self.scale + self.corner


def frames(film: Path, start: float, seconds: float) -> list[Frame]:
    raw = subprocess.run(  # noqa: S603 -- fixed ffmpeg argv
        ["ffmpeg", "-v", "error", "-ss", f"{start:.3f}", "-i", str(film), "-t", f"{seconds:.3f}"]
        + ["-vf", f"fps={FPS},scale={WIDTH}:{HEIGHT}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        capture_output=True,
        check=True,
    ).stdout
    return list(np.frombuffer(raw, np.uint8).reshape(-1, HEIGHT, WIDTH, 3))


def route_in(frame: Frame, course: Sequence[Position], *, colours: int = 1) -> DrawnRoute:
    """The best way to lay the course, north up, over the lines of a frame. A route has one of
    the map's `PALETTE`, a whole journey several."""
    masks = [_lines(frame, colour) for colour in PALETTE]
    if colours > 1:
        masks = [np.logical_or.reduce(masks)]
    found = [_laid(mask, _flat(course, course)) for mask in masks if mask.sum() > 200]
    nothing = DrawnRoute(0.0, 0.0, 0.0, np.zeros(2))
    return max(found, key=lambda route: min(route.course, route.line), default=nothing)


def line_reaches(frame: Frame, position: Position, course: Sequence[Position]) -> bool:
    """Whether the line is drawn up to a place on the course: some of it is in colour, unless
    the place is where the course begins."""
    apart = np.hypot(*(_flat(course, course) - _flat([position], course)[0]).T)
    if apart.argmin() < 0.05 * len(course):
        return True
    return max(int(_lines(frame, colour).sum()) for colour in PALETTE) > 300


def stands_still(shown: Sequence[Frame], asset_id: str) -> float:
    """The longest a large picture of this colour stays where it is, in seconds."""
    longest = held = 0
    last = None
    for frame in shown:
        at, share = _picture(frame, asset_id)
        large = share > 0.05
        still = large and last is not None and np.hypot(*(at - last)) < 2
        held = held + 1 if still else 0
        longest, last = max(longest, held), at if large else None
    return longest / FPS


def are_at_their_places(
    frame: Frame, route: DrawnRoute, course: Sequence[Position], taken: dict[str, Position]
) -> bool:
    """Whether each small picture is beside the place it was taken at, and not another's."""
    seen = [_picture(frame, asset_id) for asset_id in taken]
    if any(share < 0.001 for _, share in seen):
        return False
    places = [route.place_of(position, course) for position in taken.values()]
    away = np.array([[np.hypot(*(at - place)) for place in places] for at, _ in seen])
    own = range(len(taken))
    nearest = min(away[own, order].sum() for order in map(list, permutations(own)))
    # Photos taken a few steps apart share a place at this scale: either may be the nearer.
    swapped = away[own, own].sum() > nearest + 0.01 * WIDTH
    return bool(away[own, own].max() < 0.2 * WIDTH and not swapped)


def _picture(frame: Frame, asset_id: str) -> tuple[NDArray[np.float64], float]:
    """The middle of what has a picture's colour, thin lines aside, and its share of the frame."""
    mask = _like(frame, COLOURS[asset_id], 30).astype(np.uint8)
    solid = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((_LINE_PX, _LINE_PX), np.uint8))
    down, across = np.nonzero(solid)
    if not len(down):
        return np.zeros(2), 0.0
    return np.array([across.mean(), down.mean()]), float(solid.mean())


def _lines(frame: Frame, colour: tuple[int, int, int]) -> NDArray[np.bool_]:
    mask = _like(frame, colour, 40).astype(np.uint8)
    solid = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((_LINE_PX, _LINE_PX), np.uint8))
    around = cv2.dilate(solid, np.ones((9, 9), np.uint8))
    return (mask > 0) & (around == 0)


def _like(frame: Frame, colour: tuple[int, int, int], within: int) -> NDArray[np.bool_]:
    return np.abs(frame.astype(int) - np.array(colour)).max(axis=2) < within


def _flat(positions: Sequence[Position], course: Sequence[Position]) -> NDArray[np.float64]:
    """Positions as maps draw them (Mercator), to the east and down from the course's middle."""
    middle = _mercator(course).mean(axis=0)
    return _mercator(positions) - middle


def _mercator(positions: Sequence[Position]) -> NDArray[np.float64]:
    at = np.radians(np.array(positions))
    return np.stack([at[:, 1], -np.arcsinh(np.tan(at[:, 0]))], axis=1)


def _laid(mask: NDArray[np.bool_], course: NDArray[np.float64]) -> DrawnRoute:
    down, across = np.nonzero(mask)
    line = np.stack([across, down], axis=1).astype(float)
    low, high = np.percentile(line, 0.5, axis=0), np.percentile(line, 99.5, axis=0)
    wide = course.max(axis=0) - course.min(axis=0)
    scale = float((high - low).max() / wide.max())
    corner = (low + high) / 2 - scale * (course.max(axis=0) + course.min(axis=0)) / 2
    course = _evenly(course)
    away, label = cv2.distanceTransformWithLabels(
        (~mask).astype(np.uint8), cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL
    )
    named = np.zeros((label.max() + 1, 2))
    named[label[mask]] = line
    for _ in range(30):
        at = _inside(course * scale + corner)
        near = away[at[:, 1], at[:, 0]] < 40
        if near.sum() < 10:
            break
        own, there = course[near], named[label[at[near, 1], at[near, 0]]]
        apart = own - own.mean(axis=0)
        scale = float((apart * (there - there.mean(axis=0))).sum() / (apart**2).sum())
        corner = there.mean(axis=0) - scale * own.mean(axis=0)
    laid = course * scale + corner
    at = _inside(laid)
    drawn = np.ones(mask.shape, np.uint8)
    cv2.polylines(drawn, [np.round(laid).astype(np.int32)], False, 0, 1)
    off = cv2.distanceTransform(drawn, cv2.DIST_L2, 5)
    return DrawnRoute(
        float((away[at[:, 1], at[:, 0]] < _NEAR_PX).mean()),
        float((off[mask] < _NEAR_PX).mean()),
        scale,
        corner,
    )


def _evenly(course: NDArray[np.float64]) -> NDArray[np.float64]:
    along = np.concatenate(([0.0], np.cumsum(np.hypot(*np.diff(course, axis=0).T))))
    steps = np.linspace(0, along[-1], 400)
    return np.stack([np.interp(steps, along, course[:, axis]) for axis in (0, 1)], axis=1)


def _inside(at: NDArray[np.float64]) -> NDArray[np.int64]:
    return np.clip(np.round(at).astype(int), 0, (WIDTH - 1, HEIGHT - 1))
