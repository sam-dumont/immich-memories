"""What a picture from space says of the ground, brought into a paper map: its light and dark, and
part of its colour.

The large tones come from the year's cloudless composite, which has no patches. A finer picture
gives what is smaller than a street block, where the two agree on what is there: one taken on
another day may show clouds, or another winter's snow.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import NamedTuple

import cv2
import numpy as np
from numpy.typing import NDArray

from immich_memories.route_map.plane import finer_than_usual

__all__ = [
    "LIGHT",
    "LUMA",
    "TOWN",
    "Strength",
    "Structure",
    "into_paper",
]

Floats32 = NDArray[np.float32]

LUMA = np.array([0.2126, 0.7152, 0.0722], np.float32)
# Metres: what the tones are compared with, what the fine picture adds to, and how far around a
# place the two pictures are compared.
_WIDE_M, _FINE_M, _AGREE_M = 900.0, 45.0, 500.0


class Strength(NamedTuple):
    """How much of the picture's light and dark, and of its colour, the paper lets through."""

    detail: float
    colour: float
    gain: float


# A town is known by its detail. Country is a printed map: there the picture is only a breath.
LIGHT, TOWN = Strength(0.50, 0.34, 1.0), Strength(0.80, 0.62, 0.975)
_HOLE_M, _FAR_FROM_DATA_M = 300.0, 1200.0
# The share of a place's surroundings that has data, from which it counts as known; and the slope
# from which the picture's own light and shade tell.
_KNOWN, _STEEP = 0.02, 0.15


class Structure:
    """What the satellite says of a grid. It keeps a number for each cell; the colours are made a
    few rows at a time, for a map is as large as the rest of the film's making allows."""

    def __init__(
        self,
        composite: NDArray[np.uint8],
        fine: NDArray[np.uint8] | None,
        heights: Floats32,
        cell: float,
    ) -> None:
        """`composite` is RGB as roots of its brightness, 0 where it has nothing; `fine` is how
        bright the finer picture is, 0 where there is none."""
        self._composite = composite
        # What touches a hole is half empty itself: its edge would be drawn as an outline.
        there = cv2.erode((composite.min(axis=2) > 0).astype(np.uint8), np.ones((5, 5), np.uint8))
        self._there = there
        hole = _HOLE_M / cell
        self._have = _Soft(there, hole)
        self._around = _Soft(composite * there[..., None], hole)
        # Far from any data nothing is known: the colour fades out before it ends.
        self._sure = _Soft(there, _FAR_FROM_DATA_M / cell)
        tone = self._tone()
        known = (self._have.whole() > _KNOWN).astype(np.float32)
        tone *= known
        wide = _WIDE_M / cell
        usual = _Soft(tone, wide).whole()
        usual /= np.maximum(_Soft(known, wide).whole(), 1e-3)
        light = tone - usual
        del usual
        if fine is not None and fine.any():
            _add_the_fine(light, tone, fine, cell)
        del tone
        _take_slopes_out(light, heights, cell)
        light *= known
        # How much lighter or darker the ground is than what lies around it, as a logarithm.
        self.light = light

    def _filled(self, rows: slice) -> Floats32:
        """The composite in these rows, its holes filled from around them. 1 is about usual."""
        seen = self._composite[rows].astype(np.float32)
        have = self._have.rows(rows)
        around = self._around.rows(rows) / np.maximum(have, 1e-3)[..., None]
        holes = (self._there[rows] == 0)[..., None]
        seen = np.where(holes, np.where(have[..., None] > _KNOWN, around, 147.0), seen)
        return np.asarray(np.maximum(seen / 147.0, 0.02), np.float32)

    def _tone(self) -> Floats32:
        out = np.empty(self._there.shape, np.float32)
        for rows in _some(len(out)):
            out[rows] = np.log(self._filled(rows) @ LUMA + 0.06)
        return out

    def colour(self, rows: slice) -> Floats32:
        """The colour there, 1 in every channel for grey."""
        seen = self._filled(rows)
        own = seen / (seen @ LUMA + 0.06)[..., None] - 1
        own *= (np.clip(self._sure.rows(rows), 0, 1) ** 2)[..., None]
        return np.asarray(own + 1, np.float32)


class _Soft:
    """A wide blur, kept small and made large again where it is asked for."""

    def __init__(self, values: np.ndarray, sigma: float) -> None:
        self._shape = high, wide = values.shape[:2]
        less = max(1, int(sigma // 6))
        size = (max(8, wide // less), max(8, high // less))
        small = cv2.resize(values, size, interpolation=cv2.INTER_AREA).astype(np.float32)
        self._small = cv2.GaussianBlur(small, (0, 0), max(sigma / less, 0.3))

    def rows(self, rows: slice) -> Floats32:
        high, wide = self._shape
        small_high, small_wide = self._small.shape[:2]
        down, across = small_high / high, small_wide / wide
        move = np.array(
            [
                [across, 0, 0.5 * across - 0.5],
                [0, down, (rows.start + 0.5) * down - 0.5],
            ],
            np.float32,
        )
        return np.asarray(
            cv2.warpAffine(
                self._small,
                move,
                (wide, rows.stop - rows.start),
                flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
                borderMode=cv2.BORDER_REPLICATE,
            ),
            np.float32,
        )

    def whole(self) -> Floats32:
        return self.rows(slice(0, self._shape[0]))


def _some(rows: int, at_once: int = 512) -> Iterator[slice]:
    for start in range(0, rows, at_once):
        yield slice(start, min(start + at_once, rows))


def _add_the_fine(light: Floats32, tone: Floats32, fine: NDArray[np.uint8], cell: float) -> None:
    """In place, where the two pictures agree on what is there."""
    detail = np.log(fine.astype(np.float32) / 255 + 0.10)
    # Where nothing finer was fetched there is nothing to compare: it isn't black.
    there = (fine > 0).astype(np.float32)
    wide = 160 / cell
    around = _Soft(detail * there, wide).whole()
    around /= np.maximum(_Soft(there, wide).whole(), 1e-3)
    detail = np.where(there > 0, detail, around)
    del around
    near = detail - _Soft(detail, _FINE_M / cell).whole()
    one = _Soft(detail, 30 / cell).whole() - _Soft(detail, 160 / cell).whole()
    del detail
    two = _Soft(tone, 30 / cell).whole() - _Soft(tone, 160 / cell).whole()
    one *= there
    two *= there
    del there
    wide = _AGREE_M / cell
    same, of_one, of_two = (_Soft(each, wide) for each in (one * two, one * one, two * two))
    del one, two
    spread = _Soft(near * near, 400 / cell)
    # Over as much of the frame from close by as from further off.
    ends = _Soft((fine > 0).astype(np.uint8), 400 / cell / finer_than_usual(cell))
    soft = _Soft(light, max(1.0, 14 / cell))
    for rows in _some(len(light)):
        alike = same.rows(rows) / np.sqrt(np.maximum(of_one.rows(rows) * of_two.rows(rows), 1e-9))
        trust = np.clip((alike - 0.15) / 0.35, 0, 1)
        # It ends softly where nothing finer was fetched.
        trust = trust * trust * (3 - 2 * trust) * np.clip(ends.rows(rows) * 2 - 1, 0, 1)
        trust *= fine[rows] > 0
        usual = np.sqrt(np.maximum(spread.rows(rows), 0)) + 0.05
        mixed = soft.rows(rows) + near[rows] * np.clip(0.16 / usual, 0.5, 1.6)
        light[rows] += (mixed - light[rows]) * trust


def _take_slopes_out(light: Floats32, heights: Floats32, cell: float) -> None:
    """The picture's sun isn't the map's: what goes with the slope is taken out, in place."""
    soft = _Soft(heights, 25 / cell)

    def slopes(rows: slice) -> Floats32:
        first = max(0, rows.start - 1)
        high = soft.rows(slice(first, min(rows.stop + 1, len(heights))))
        own = slice(rows.start - first, rows.stop - first)
        across = cv2.Sobel(high, cv2.CV_32F, 1, 0, ksize=3)[own] / (8 * cell)
        down = cv2.Sobel(high, cv2.CV_32F, 0, 1, ksize=3)[own] / (8 * cell)
        return np.stack([across, down, across * across + down * down], axis=-1).astype(np.float32)

    every = max(1, len(light) // 700)
    known, seen = [], []
    for rows in _some(len(light)):
        known.append(slopes(rows)[::every, ::every].reshape(-1, 3))
        seen.append(light[rows][::every, ::every].reshape(-1))
    steep = np.concatenate(known)
    if float(np.percentile(steep[:, 2], 90)) < _STEEP**2:
        return
    level = np.ones((len(steep), 1), np.float32)
    parts = np.linalg.lstsq(np.hstack([steep, level]), np.concatenate(seen), rcond=None)[0]
    for rows in _some(len(light)):
        light[rows] -= np.clip(slopes(rows) @ parts[:3], -0.8, 0.8)


def into_paper(
    painted: Floats32,
    light: Floats32,
    colour: Floats32,
    town: Floats32,
    water: Floats32,
    bare: Floats32,
) -> Floats32:
    """The painted land with the satellite in it, more of it the more of a town a place is.
    None on `bare` heights, snow and steep slopes, where pictures of other days show clouds, shade
    and old snow, and the relief says enough. RGB."""
    much = [one + (two - one) * town for one, two in zip(LIGHT, TOWN, strict=True)]
    luma = painted @ LUMA
    own = painted / np.maximum(luma, 1)[..., None]
    tame = 1 + 0.42 * np.tanh((colour - 1) / 0.42)
    # Roofs and bare soil are as warm as the paper, never red.
    red = np.minimum(tame[..., 0], tame[..., 1] * 1.09)
    tame = np.stack([red, tame[..., 1], np.clip(tame[..., 2], 0.74, 1.22)], axis=-1)
    tame /= (tame @ LUMA)[..., None]
    share = (much[1] * (1 - 0.95 * water) * (1 - bare))[..., None]
    detail = np.tanh(light / 0.45) * 0.45 * (1 - 0.92 * water) * (1 - 0.9 * bare)
    lit = luma * much[2] * np.exp(much[0] * (detail - 0.03))
    return np.asarray((own * (1 - share) + tame * share) * lit[..., None], np.float32)
