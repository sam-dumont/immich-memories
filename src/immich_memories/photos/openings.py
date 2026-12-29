"""An opening on a photo that a camera could walk through: an arch, a doorway, a window with a view.

Read from the pixels alone. A shape of a calm size is laid on the photo's edges, its line is drawn
onto them, and then it is made exact: right beside it, each pixel is view or wall by which of the
two it looks like there. It has to be darker all around than inside, and to have wall on both sides.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from immich_memories.photos.opening_outline import exact_outline, on_its_edges
from immich_memories.photos.opening_shapes import Shape, shape_points

__all__ = ["SeenOpening", "level_line", "opening_on"]

# The least a shape has to follow the photo's edges.
_FITS = 1.2
# How much lighter the view is than the wall, over all and where it is least, of 100.
_LIGHTER, _LIGHTER_ALL_AROUND = 20.0, 10.0
# A wall lighter than this isn't in the shade, and a view darker than that isn't outdoors.
_DARK_WALL, _LIT_VIEW = 45.0, 75.0
# Bluer than this above it, the "wall" is a sky with something standing in front of it.
_NO_SKY = -15.0
# The wall beside it, in shares of the photo's width.
_WALL_BESIDE = 0.05
# Lines this close to the clearest one, and within so many rows of it, are the same line.
_AS_CLEAR, _THICK = 0.97, 4
# Beside a horizon, nearly all of the sky looks like the sky and all under it like what is there.
# Photos with one had 0.95 and more, receipts, screens and faces 0.94 at most. So much of the
# photo's height counts as beside it, less the few rows it is thick.
_ON_ITS_SIDE, _BESIDE, _ON_THE_LINE = 0.95, 0.1, 0.01
# The photo is looked at this many pixels high, its lines on this many along the longer side.
_HIGH, _LONG = 400, 480

Line = tuple[float, float]


@dataclass(frozen=True, slots=True)
class SeenOpening:
    """`outline` is in shares of the photo. `sill` is how clearly it ends at the bottom: a railing
    does, a floor that goes on through it does not. `line` is the horizon in its view, by its height at
    the photo's left and right edge: a level line with one thing above it and another below."""

    outline: np.ndarray
    sill: float
    line: Line | None


def opening_on(picture: np.ndarray) -> SeenOpening | None:
    """The opening on a BGR photo, or None without a clear one."""
    found = _best_shape(picture)
    if found is None:
        return None
    outline = on_its_edges(picture, *found)
    if not _shows_a_lit_view(picture, outline):
        return None
    exact = exact_outline(picture, outline)
    if exact is None:
        return None
    line = level_line(picture, exact)
    if line is not None and not _parts_the_view(picture, exact, line):
        line = None
    return SeenOpening(exact, _sill(picture, outline), line)


def _best_shape(picture: np.ndarray, size: int = 112) -> tuple[Shape, bool] | None:
    """The shape that follows the edges best, and whether it is lighter inside."""
    high, wide = picture.shape[:2]
    zoom = size / max(high, wide)
    small = cv2.resize(
        picture, (round(wide * zoom), round(high * zoom)), interpolation=cv2.INTER_AREA
    )
    light = cv2.GaussianBlur(cv2.cvtColor(small, cv2.COLOR_BGR2LAB), (0, 0), 0.8)[..., 0]
    light = light.astype(np.float32)
    across, down = cv2.Sobel(light, 5, 1, 0) / 8, cv2.Sobel(light, 5, 0, 1) / 8
    strength = np.hypot(across, down)
    strength = np.minimum(strength / max(3.0, float(np.percentile(strength, 70))), 1.5)
    way = np.arctan2(down, across)
    points = shape_points(small.shape[1], small.shape[0])
    if points is None:
        return None
    ways = points.ways
    best: tuple[float, Shape, bool] | None = None
    for lit_inside in (False, True):
        edges = np.zeros((ways, *light.shape), np.float32)
        for turn in range(ways):
            along = np.cos(way - (np.pi if lit_inside else 0) - turn * 2 * np.pi / ways)
            edges[turn] = cv2.dilate(
                ((along > 0.75) * strength).astype(np.float32), np.ones((3, 3), np.uint8)
            )
        fits = points.fits(edges)
        row = int(fits.argmax())
        if best is None or fits[row] > best[0]:
            best = float(fits[row]), points.shape(row), lit_inside
    if best is None or best[0] < _FITS:
        return None
    return best[1], best[2]


def _shows_a_lit_view(picture: np.ndarray, outline: np.ndarray) -> bool:
    """Whether what is inside is a bright view with a dark wall around it, on both sides too."""
    if min(outline[:, 0].min(), 1 - outline[:, 0].max()) < _WALL_BESIDE:
        return False
    high, wide = _HIGH, round(picture.shape[1] * _HIGH / picture.shape[0])
    lab = _lab(cv2.resize(picture, (wide, high), interpolation=cv2.INTER_AREA))
    inside = np.zeros((high, wide), np.uint8)
    cv2.fillPoly(inside, [(outline * [wide, high]).astype(int)], 1)
    rows, columns = np.mgrid[:high, :wide]
    top, bottom = outline[:, 1].min(), outline[:, 1].max()
    framed = cv2.copyMakeBorder(inside, 1, 1, 1, 1, cv2.BORDER_CONSTANT)
    depth = cv2.distanceTransform(framed, cv2.DIST_L2, 5)[1:-1, 1:-1]
    away = cv2.distanceTransform(1 - inside, cv2.DIST_L2, 5)
    sides = rows < (top + (bottom - top) * 0.8) * high
    wall, view = (away > 3) & (away < 34) & sides, (depth > 3) & (depth < 34) & sides
    if wall.sum() < 200 or view.sum() < 200:
        return False
    middle = outline[:, 0].mean() * wide, (top + (bottom - top) * 0.55) * high
    turn = np.arctan2(rows - middle[1], columns - middle[0])
    lighter = _lighter_by_part(lab[..., 0], view, wall, turn)
    over_it = (away > 3) & (away < 40) & (rows < (top + bottom) / 2 * high)
    return bool(
        lab[view][:, 0].mean() - lab[wall][:, 0].mean() >= _LIGHTER
        and lighter >= _LIGHTER_ALL_AROUND
        and lab[(away > 3) & (rows < bottom * high)][:, 0].mean() <= _DARK_WALL
        and over_it.any()
        and lab[over_it][:, 2].mean() > _NO_SKY
        and np.percentile(lab[depth > 6][:, 0], 90) >= _LIT_VIEW
    )


def _lighter_by_part(
    light: np.ndarray, view: np.ndarray, wall: np.ndarray, turn: np.ndarray, parts: int = 16
) -> float:
    """How much lighter the view is than the wall right beside it, where that is nearly least."""
    part = ((turn + np.pi) / (2 * np.pi) * parts).astype(int) % parts
    steps = [
        light[view & (part == n)].mean() - light[wall & (part == n)].mean()
        for n in range(parts)
        if (view & (part == n)).sum() > 40 and (wall & (part == n)).sum() > 40
    ]
    return float(np.percentile(steps, 20)) if steps else 0.0


def _sill(picture: np.ndarray, outline: np.ndarray) -> float:
    """How different the picture is right under the opening from right above its lower edge."""
    wide, high = 300, _HIGH
    lab = _lab(cv2.resize(picture, (wide, high), interpolation=cv2.INTER_AREA))
    edge = outline[:, 1].max() * high
    left, right = (int(x) for x in np.percentile(outline[:, 0], [15, 85]) * wide)
    over = lab[int(max(edge - 12, 0)) : int(edge - 3), left:right]
    under = lab[int(edge + 3) : int(min(edge + 12, high)), left:right]
    if not over.size or not under.size:
        return 0.0
    return float(np.linalg.norm(np.median(over, (0, 1)) - np.median(under, (0, 1))))


def level_line(
    picture: np.ndarray, outline: np.ndarray | None = None, near: float | None = None
) -> Line | None:
    """A line that runs level over the whole view, such as a horizon: its height at the photo's
    left and right edge. `outline`: look inside this opening. `near`: only around this height."""
    high, wide = picture.shape[:2]
    zoom = _LONG / max(high, wide)
    small = cv2.resize(picture, None, fx=zoom, fy=zoom, interpolation=cv2.INTER_AREA)
    lab = cv2.cvtColor(small, cv2.COLOR_BGR2LAB).astype(np.float32)
    high, wide = lab.shape[:2]
    step = np.zeros_like(lab)
    step[3:-3] = lab[6:] - lab[:-6]
    looked_at = np.ones((high, wide), bool)
    if outline is not None:
        inside = np.zeros((high, wide), np.uint8)
        cv2.fillPoly(inside, [(outline * [wide, high]).astype(int)], 1)
        looked_at = cv2.erode(inside, np.ones((13, 13), np.uint8)) > 0
    columns = np.flatnonzero(looked_at.any(axis=0))
    if not len(columns):
        return None
    allowed = np.ones(high, bool)
    if near is not None:
        allowed = np.abs((np.arange(high) + 0.5) / high - near) <= 0.1
    slopes = np.linspace(-0.05, 0.05, 21)
    clear = np.array([_clear_rows(step, looked_at, columns, slope) for slope in slopes]) * allowed
    if not clear.any():
        return None
    # A line is a few rows thick, so several fit it as well as the best: the middle one is it.
    best = np.unravel_index(int(clear.argmax()), clear.shape)
    fits, rows = np.nonzero(clear >= clear[best] * _AS_CLEAR)
    beside = np.abs(rows - best[1]) <= _THICK
    row, half = rows[beside].mean() + 0.5, slopes[fits[beside]].mean() * wide / 2
    return float((row - half) / high), float((row + half) / high)


def _parts_the_view(picture: np.ndarray, outline: np.ndarray, line: Line, size: int = 400) -> bool:
    """Whether the line has one thing above it and another below, as far as a horizon does. A line
    printed on paper or a screen has the same on both sides."""
    lab = _lab(cv2.resize(picture, (size, size), interpolation=cv2.INTER_AREA))
    inside = np.zeros((size, size), np.uint8)
    cv2.fillPoly(inside, [np.round(outline * size).astype(int)], 1)
    seen = cv2.erode(inside, np.ones((11, 11), np.uint8)) > 0
    rows, columns = np.mgrid[:size, :size] / size
    under = rows - (line[0] + (line[1] - line[0]) * columns)
    beside = seen & (np.abs(under) > _ON_THE_LINE) & (np.abs(under) < _BESIDE + _ON_THE_LINE)
    above, below = lab[beside & (under < 0)], lab[beside & (under > 0)]
    if not len(above) or not len(below):
        return False
    one, other = np.median(above, axis=0), np.median(below, axis=0)
    middle, way = (one + other) / 2, one - other
    own = ((above - middle) @ way > 0).mean() + ((below - middle) @ way < 0).mean()
    return bool(own / 2 >= _ON_ITS_SIDE)


def _clear_rows(
    step: np.ndarray, looked_at: np.ndarray, columns: np.ndarray, slope: float
) -> np.ndarray:
    """How clear a line of this slope is at each height: 0 where the picture changes one way in
    one place and otherwise in another, or where the view is narrower than the line."""
    high, wide = looked_at.shape
    rows = np.arange(high)[:, None] + np.round(slope * (columns - wide / 2)).astype(int)[None]
    held = np.clip(rows, 0, high - 1)
    seen = (rows >= 0) & (rows < high) & looked_at[held, columns[None]]
    changes = step[held, columns[None]]
    clear = np.zeros(high)
    for row in np.flatnonzero(seen.mean(axis=1) > 0.9):
        here = changes[row][seen[row]]
        middle = np.median(here, axis=0)
        size = float(np.linalg.norm(middle))
        alike = float((here @ (middle / max(size, 1e-6)) > 4).mean())
        clear[row] = size * alike if alike > 0.85 else 0.0
    return clear


def _lab(picture: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(picture.astype(np.float32) / 255, cv2.COLOR_BGR2LAB)
