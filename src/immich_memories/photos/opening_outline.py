"""The outline of an opening, from the shape that was found to the very pixels of its edge."""

from __future__ import annotations

import cv2
import numpy as np

from immich_memories.photos.opening_shapes import Shape

__all__ = ["exact_outline", "on_its_edges"]

# How far from the shape its edge may be, in pixels of a photo of `_LONG` on its longer side.
_REACH, _LONG = 14, 480
# Points along the top, and along each side down to the photo's bottom.
_TOP, _SIDE = 41, 60
# The least an edge is lighter inside to count as one.
_AN_EDGE = 6
# The exact edge is at most this far from the outline, in shares of the photo's longer side.
_NEAR = 0.035


def on_its_edges(picture: np.ndarray, shape: Shape, lit_inside: bool) -> np.ndarray:
    """The shape laid on the photo's own edges, its sides followed down as far as they go."""
    edges = _Edges(picture, lit_inside)
    down = np.linspace(shape.top + shape.rise, 0.985, _SIDE)
    sides, ends = [], []
    for way in (-1.0, 1.0):
        across = np.full(_SIDE, shape.middle + way * shape.wide / 2)
        moved, there = edges.followed(across, down, np.full(_SIDE, way), np.zeros(_SIDE))
        sides.append(_calm(across + way * moved / edges.wide))
        ends.append(_last_row(down, there, shape.bottom))
    across, down_top, out_x, out_y = _top_of(shape, edges.wide, edges.high)
    moved, _ = edges.followed(across, down_top, out_x, out_y)
    top = np.stack(
        [
            _calm(across + out_x * moved / edges.wide),
            _calm(down_top + out_y * moved / edges.high),
        ],
        axis=1,
    )
    kept = down <= max(shape.bottom, min(ends))
    left, right = (np.stack([side[kept], down[kept]], axis=1) for side in sides)
    return np.clip(np.vstack([left[::-1], top[2:-2], right]), 0, 1)


def _top_of(shape: Shape, wide: int, high: int) -> tuple[np.ndarray, ...]:
    """Points along the top in shares of the photo, and which way is out there in pixels."""
    half = shape.wide / 2
    if not shape.rise:
        across = np.linspace(shape.middle - half, shape.middle + half, _TOP)
        return across, np.full(_TOP, shape.top), np.zeros(_TOP), -np.ones(_TOP)
    turn = np.linspace(np.pi, 2 * np.pi, _TOP)
    out_x, out_y = np.cos(turn) / (half * wide), np.sin(turn) / (shape.rise * high)
    size = np.hypot(out_x, out_y)
    across = shape.middle + np.cos(turn) * half
    return across, shape.top + shape.rise * (1 + np.sin(turn)), out_x / size, out_y / size


def _last_row(down: np.ndarray, there: np.ndarray, bottom: float) -> float:
    """How far down a side goes: as long as most of its last bit still has an edge."""
    for row in range(8, _SIDE):
        if down[row] > bottom and there[max(0, row - 7) : row + 1].mean() < 0.5:
            return float(down[row - 6])
    return float(down[-1])


def _calm(values: np.ndarray) -> np.ndarray:
    return cv2.medianBlur(np.asarray(values, np.float32)[None], 5)[0]


class _Edges:
    """How much lighter the photo is on the inner side of a line, along it."""

    def __init__(self, picture: np.ndarray, lit_inside: bool) -> None:
        zoom = _LONG / max(picture.shape[:2])
        size = round(picture.shape[1] * zoom), round(picture.shape[0] * zoom)
        small = cv2.resize(picture, size, interpolation=cv2.INTER_AREA)
        light = cv2.cvtColor(small, cv2.COLOR_BGR2LAB)[..., 0].astype(np.float32)
        self._light = cv2.GaussianBlur(light, (0, 0), 1.5)
        self._way = 1 if lit_inside else -1
        self.wide, self.high = size

    def followed(self, across, down, out_x, out_y) -> tuple[np.ndarray, np.ndarray]:
        """How far out the edge is at each point of a line, as one line without jumps, and
        whether there is one."""
        steps = np.arange(-_REACH, _REACH + 1)

        def seen(by: float) -> np.ndarray:
            return np.array(
                [
                    self._at(
                        across + out_x * (d + by) / self.wide, down + out_y * (d + by) / self.high
                    )
                    for d in steps
                ]
            )

        lighter = self._way * (seen(-2.5) - seen(2.5)).T
        best = _unbroken(np.clip(lighter, -10, 60) - np.abs(steps)[None] * 0.6)
        return steps[best].astype(float), lighter[np.arange(len(best)), best] > _AN_EDGE

    def _at(self, across: np.ndarray, down: np.ndarray) -> np.ndarray:
        columns = np.asarray(across, np.float32)[None] * self.wide - 0.5
        rows = np.asarray(down, np.float32)[None] * self.high - 0.5
        return cv2.remap(
            self._light, columns, rows, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE
        )[0]


def _unbroken(worth: np.ndarray) -> np.ndarray:
    """The column with the most worth in each row, at most two columns from the row before."""
    moves = np.array([-2, -1, 0, 1, 2])
    rows, columns = worth.shape
    total, came = worth.copy(), np.zeros((rows, columns), int)
    for row in range(1, rows):
        before = np.stack([np.roll(total[row - 1], m) - abs(m) * 4 for m in moves])
        best = before.argmax(0)
        total[row] += before.max(0)
        came[row] = np.clip(np.arange(columns) - moves[best], 0, columns - 1)
    way = [int(total[-1].argmax())]
    for row in range(rows - 1, 0, -1):
        way.append(int(came[row][way[-1]]))
    return np.array(way[::-1])


def exact_outline(picture: np.ndarray, outline: np.ndarray) -> np.ndarray | None:
    """The outline to the pixel: near it, each one is view or wall by which of the two it looks
    like right there. None where they can't be told apart."""
    high, wide = picture.shape[:2]
    lab = cv2.cvtColor(picture.astype(np.float32) / 255, cv2.COLOR_BGR2LAB)
    inside = np.zeros((high, wide), np.uint8)
    cv2.fillPoly(inside, [np.round(outline * [wide, high]).astype(np.int32)], 1)
    near = round(_NEAR * max(high, wide))
    reach = cv2.dilate(inside, _disc(near))
    view = _looks_around(lab, cv2.erode(inside, _disc(near)), near)
    wall = _looks_around(lab, cv2.dilate(inside, _disc(2 * near)) - reach, near)
    if view is None or wall is None:
        return None
    apart = view - wall
    share = ((lab - wall) * apart).sum(-1) / np.maximum((apart**2).sum(-1), 1.0)
    seen = ((share > 0.5) & (reach > 0)).astype(np.uint8)
    seen = cv2.morphologyEx(seen, cv2.MORPH_OPEN, _disc(2))
    count, parts, sizes, _ = cv2.connectedComponentsWithStats(seen, connectivity=4)
    if count < 2:
        return None
    whole = _filled((parts == 1 + int(sizes[1:, 4].argmax())).astype(np.uint8))
    # The line runs through the middle of its pixels: half of them would be left out.
    whole = cv2.dilate(whole, _disc(max(1, round(0.001 * max(high, wide)))))
    return (_longest_line(whole)[:, 0] + 0.5) / [wide, high]


def _looks_around(lab: np.ndarray, part: np.ndarray, near: int) -> np.ndarray | None:
    """What this part of the photo looks like around each pixel, or as a whole far from it."""
    if not part.any():
        return None
    weight = part.astype(np.float32)
    around = cv2.GaussianBlur(weight, (0, 0), 1.6 * near)
    looks = np.dstack(
        [
            cv2.GaussianBlur(lab[..., n] * weight, (0, 0), 1.6 * near) / np.maximum(around, 1e-6)
            for n in range(3)
        ]
    )
    looks[around < 1e-4] = lab[part > 0].mean(0)
    return looks


def _filled(part: np.ndarray) -> np.ndarray:
    whole = np.zeros_like(part)
    cv2.drawContours(whole, [_longest_line(part)], -1, 1, -1)
    return whole


def _longest_line(part: np.ndarray) -> np.ndarray:
    lines = cv2.findContours(part, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0]
    return max(lines, key=cv2.contourArea)


def _disc(radius: int) -> np.ndarray:
    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * radius + 1, 2 * radius + 1))
