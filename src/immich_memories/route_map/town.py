"""The streets, parks, squares, railways and bridges of a town, printed on its map.

They come from the OpenStreetMap server in the settings, the one that knows the surfaces of roads.
Without one the satellite picture alone gives a town its detail.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import httpx
import numpy as np
from numpy.typing import NDArray

from immich_memories.route_map.plane import Grid, Plane
from immich_memories.route_map.roads import answer_kept, boxes, squares_of
from immich_memories.titles.map_look import Look
from immich_memories.tracks.line import Floats, Line

__all__ = ["STREETS", "Town", "town_around"]

logger = logging.getLogger(__name__)

Mask = NDArray[np.uint8]
_UNSAID = "A route map goes without streets: %s"
# A longer way is seen from too far for streets.
_MOST_SQUARES = 6

STREETS = {
    "motorway": 3, "trunk": 3, "primary": 3, "secondary": 2, "tertiary": 2,
    "unclassified": 1, "residential": 1, "living_street": 1, "pedestrian": 1,
}  # fmt: skip
_GREEN = ("park", "garden", "pitch", "golf_course")
_ASKED = (
    f'way["highway"~"^({"|".join(STREETS)})$"]["tunnel"!="yes"]',
    f'way["leisure"~"^({"|".join(_GREEN)})$"]',
    'relation["leisure"="park"]',
    'way["place"="square"]',
    'way["railway"="rail"]["tunnel"!="yes"]["service"!~"."]',
)
# Metres a street of each rank is wide on the map, how much lighter than the paper, how plainly.
# Nothing is printed further from its middle than this.
_REACH_M = 40.0
_RANKS = {1: (7, 1.055, 0.60), 2: (13, 1.065, 0.85), 3: (20, 1.07, 0.95)}


@dataclass(frozen=True)
class _Shape:
    kind: str
    latitudes: Floats = field(repr=False)
    longitudes: Floats = field(repr=False)
    bridge: bool = False


class Town:
    """What is printed over the ground of one map."""

    def __init__(self, shapes: Sequence[_Shape]) -> None:
        self._shapes = list(shapes)
        self._on: tuple[Plane, list[tuple[_Shape, Floats, Floats]]] | None = None

    def __bool__(self) -> bool:
        return bool(self._shapes)

    def _placed(self, plane: Plane) -> list[tuple[_Shape, Floats, Floats]]:
        """The shapes in metres, worked out once: the ground is printed on a part at a time."""
        if self._on is None or self._on[0] != plane:
            shapes = ((one, *plane.metres(one.latitudes, one.longitudes)) for one in self._shapes)
            self._on = plane, list(shapes)
        return self._on[1]

    def print_on(
        self, picture: Mask, grid: Grid, water: NDArray[np.bool_], *, plane: Plane, look: Look
    ) -> None:
        """In place, one mask at a time: a picture of the whole ground is large enough. `water` is
        where on the grid it is."""
        left, top = grid.x0 - _REACH_M, grid.y0 - _REACH_M
        right = grid.x0 + grid.columns * grid.cell + _REACH_M
        bottom = grid.y0 + grid.rows * grid.cell + _REACH_M
        paper = np.array(look.paper, np.float32)
        by_kind: dict[str, list[tuple[NDArray[np.int32], bool]]] = {}
        for shape, x, y in self._placed(plane):
            if x.max() < left or x.min() > right or y.max() < top or y.min() > bottom:
                continue
            at = np.stack([(x - grid.x0) / grid.cell, (y - grid.y0) / grid.cell], axis=1) - 0.5
            corners = np.round(np.clip(at, -9999, 40_000) * 16).astype(np.int32)
            by_kind.setdefault(shape.kind, []).append((corners.reshape(-1, 1, 2), shape.bridge))
        mask: Mask = np.zeros(picture.shape[:2], np.uint8)

        def drawn(kind: str, metres: float, *, filled: bool = False, bridges: bool = False) -> Mask:
            mask[:] = 0
            for corners, bridge in by_kind.get(kind, ()):
                if filled:
                    cv2.fillPoly(mask, [corners], 255, cv2.LINE_AA, 4)
                elif bridge or not bridges:
                    wide = max(1, round(metres / grid.cell))
                    cv2.polylines(mask, [corners], False, 255, wide, cv2.LINE_AA, 4)
            return mask

        dry = ~water
        _print(picture, drawn("green", 0, filled=True), paper * (0.80, 0.90, 0.74), 0.5, dry)
        _print(picture, drawn("square", 0, filled=True), np.minimum(paper * 1.05, 255), 0.7, dry)
        for rank, (wide, light, share) in _RANKS.items():
            colour, edge = np.minimum(paper * light, 255), paper * (0.72, 0.70, 0.66)
            if rank > 1:
                _print(picture, drawn(str(rank), wide + 6), edge, 0.5, dry)
            _print(picture, drawn(str(rank), wide), colour, share, dry)
            _print(picture, drawn(str(rank), wide + 8, bridges=True), paper * 0.62, 0.7, water)
            _print(picture, drawn(str(rank), wide, bridges=True), colour, 0.95, water)
        _print(picture, drawn("rail", 5), paper * 0.50, 0.7)


def _print(
    picture: Mask,
    mask: Mask,
    colour: np.ndarray,
    share: float,
    where: NDArray[np.bool_] | None = None,
) -> None:
    for start in range(0, len(mask), 256):
        rows = slice(start, start + 256)
        there = mask[rows] > 0
        if where is not None:
            there &= where[rows]
        if not there.any():
            continue
        cover = mask[rows][there].astype(np.float32)[:, None] / 255 * share
        under = picture[rows][there].astype(np.float32)
        picture[rows][there] = np.clip(under + (colour - under) * cover + 0.5, 0, 255)


def town_around(
    address: str, line: Line, folder: Path, *, client: httpx.Client | None = None
) -> Town:
    """The town around a line, an empty one where nobody may be asked or nobody knows."""
    squares = squares_of(line)
    if not address or len(squares) > _MOST_SQUARES:
        return Town(())
    question = "(" + "".join(f"{asked}{box};" for box in boxes(squares) for asked in _ASKED) + ");"
    return Town(answer_kept(address, question, folder, _shapes, _UNSAID, client=client))


def _shapes(elements: Sequence[dict[str, object]]) -> list[_Shape]:
    return [shape for element in elements for shape in _of(element)]


def _of(element: dict) -> Iterator[_Shape]:
    tags = element.get("tags", {})
    kind = _kind(tags)
    if kind is None:
        return
    rings = [element.get("geometry", ())]
    rings += [m.get("geometry", ()) for m in element.get("members", ()) if m.get("role") == "outer"]
    for ring in rings:
        corners = [corner for corner in ring if corner]
        if len(corners) > 1:
            latitudes = np.array([corner["lat"] for corner in corners], float)
            longitudes = np.array([corner["lon"] for corner in corners], float)
            yield _Shape(kind, latitudes, longitudes, tags.get("bridge", "no") != "no")


def _kind(tags: dict[str, str]) -> str | None:
    checks: tuple[tuple[str, Callable[[], bool]], ...] = (
        ("green", lambda: tags.get("leisure") in _GREEN),
        ("square", lambda: tags.get("place") == "square" or tags.get("area") == "yes"),
        ("rail", lambda: tags.get("railway") == "rail"),
    )
    for kind, fits in checks:
        if fits():
            return kind
    rank = STREETS.get(tags.get("highway", ""))
    return None if rank is None else str(rank)
