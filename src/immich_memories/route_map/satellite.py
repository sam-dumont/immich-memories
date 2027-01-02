"""What a picture from space says of the ground, brought into a paper map: its light and dark, and
part of its colour.

The large tones come from the year's cloudless composite, which has no patches. A finer picture
gives what is smaller than a street block: paths, houses, single trees. Its own large tones stay
out, for one taken on another day may show clouds, or another winter's snow, and it is pieced
together from many.
"""

from __future__ import annotations

import math
from collections.abc import Iterator
from typing import NamedTuple

import cv2
import numpy as np
from numpy.typing import NDArray

from immich_memories.route_map.plane import finer_than_usual
from immich_memories.route_map.side_by_side import side_by_side

__all__ = [
    "LIGHT",
    "LUMA",
    "NEAR",
    "TOWN",
    "Strength",
    "Structure",
    "between_the_cells",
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
# How much of the finer picture's light and dark the paper lets through in the country.
NEAR = 0.55
_HOLE_M, _FAR_FROM_DATA_M = 300.0, 1200.0
# The share of a place's surroundings that has data, from which it counts as known; and the slope
# from which the picture's own light and shade tell.
_KNOWN, _STEEP = 0.02, 0.15
# A piece of the finer picture ends in a step at least this large, in logarithms, over at least
# so many metres, and this many times larger than what lies next to it.
_SEAM, _SEAM_M, _SEAM_ALONE = 0.06, 400.0, 4.0
# A road is as straight, but its other side is a step back again, no further away than this.
_ROAD_M = 30.0
# How far a seam may lean from north or west, as a slope: about as much as the grids of the
# pictures do.
_LEANS = 0.045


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
        # What the finer picture adds, as a logarithm too, and how strongly.
        self.near = np.zeros(light.shape, np.float16)
        self.grain = np.zeros(light.shape, np.float16)
        if fine is not None and fine.any():
            self._add_the_fine(light, tone, fine, cell)
        del tone
        _take_slopes_out(light, heights, cell)
        light *= known
        # How much lighter or darker the ground is than what lies around it, as a logarithm.
        self.light = light

    def _add_the_fine(
        self, light: Floats32, tone: Floats32, fine: NDArray[np.uint8], cell: float
    ) -> None:
        """The composite's own grain goes, in place, where the two pictures agree on what is
        there."""
        detail = _logarithm(fine)
        # Where nothing finer was fetched there is nothing to compare: it isn't black.
        there = (fine > 0).astype(np.float32)
        wide = 160 / cell
        around = _Soft(detail * there, wide).whole()
        around /= np.maximum(_Soft(there, wide).whole(), 1e-3)
        detail = np.where(there > 0, detail, around)
        del around
        one = _Soft(detail, 30 / cell).whole() - _Soft(detail, 160 / cell).whole()
        two = _Soft(tone, 30 / cell).whole() - _Soft(tone, 160 / cell).whole()
        one *= there
        two *= there
        del there
        wide = _AGREE_M / cell
        same, of_one, of_two = (_Soft(each, wide) for each in (one * two, one * one, two * two))
        del one, two
        _without_seams(detail, cell)
        near = detail - _Soft(detail, _FINE_M / cell).whole()
        del detail
        spread = _Soft(near * near, 400 / cell)
        # Over as much of the frame from close by as from further off.
        ends = _Soft((fine > 0).astype(np.uint8), 400 / cell / finer_than_usual(cell))
        soft = _Soft(light, max(1.0, 14 / cell))

        def band(rows: slice) -> None:
            # It ends softly where nothing finer was fetched.
            here = np.clip(ends.rows(rows) * 2 - 1, 0, 1) * (fine[rows] > 0)
            usual = np.sqrt(np.maximum(spread.rows(rows), 0)) + 0.05
            grain = here * np.clip(0.16 / usual, 0.5, 1.6)
            self.grain[rows] = grain
            self.near[rows] = _tamed(near[rows] * grain)
            alike = same.rows(rows) / np.sqrt(
                np.maximum(of_one.rows(rows) * of_two.rows(rows), 1e-9)
            )
            trust = np.clip((alike - 0.15) / 0.35, 0, 1)
            trust = trust * trust * (3 - 2 * trust) * here
            light[rows] += (soft.rows(rows) - light[rows]) * trust

        side_by_side(band, _some(len(light)), _bytes_of(light))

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

        def band(rows: slice) -> None:
            out[rows] = np.log(self._filled(rows) @ LUMA + 0.06)

        side_by_side(band, _some(len(out)), _bytes_of(out))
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


def _bytes_of(ground: np.ndarray) -> int:
    """What work on some rows of it holds: about fifteen numbers for each cell."""
    return 512 * ground.shape[1] * 60


def _logarithm(picture: NDArray[np.uint8]) -> Floats32:
    return np.asarray(np.log(picture.astype(np.float32) / 255 + 0.10), np.float32)


def _tamed(light: Floats32) -> Floats32:
    """No deep shade and no glare."""
    return np.asarray(np.tanh(light / 0.45) * 0.45, np.float32)


def between_the_cells(fine: NDArray[np.uint8], grain: Floats32, cell: float, many: int) -> Floats32:
    """What a picture on cells of `cell` metres adds to a map whose cells are as large as `many`
    of them: nothing at all once it is made as coarse. `grain` is how strongly."""
    light = _logarithm(fine)
    _without_seams(light, cell)
    high, wide = fine.shape
    usual = cv2.resize(light, (wide // many, high // many), interpolation=cv2.INTER_AREA)
    light -= cv2.resize(usual, (wide, high), interpolation=cv2.INTER_CUBIC)
    # What touches a hole would be drawn as an outline.
    there = cv2.erode((fine > 0).astype(np.uint8), np.ones((3, 3), np.uint8))
    return _tamed(light * grain * there)


def _without_seams(light: Floats32, cell: float) -> None:
    """In place. Where two of a picture's pieces meet there is a straight step, about from north to
    south or from west to east: half of it goes to either side, less of it the further away."""
    long, wide = max(1, round(_SEAM_M / cell / 2)), _FINE_M / cell
    far = math.ceil(3 * wide)
    fades = 0.5 * np.exp(-(np.arange(far) + 0.5) / wide)
    # Around a step, turned as OpenCV wants it: the step lies before the cell in the middle.
    spread = np.concatenate([-fades[::-1], fades])[None].astype(np.float32)
    for this in (light, light.T):
        above = this[:0]
        for rows in _some(len(this)):
            below = this[rows.stop : rows.stop + long]
            whole = np.ascontiguousarray(np.vstack([above, this[rows], below]))
            above = whole[len(above) : len(whole) - len(below)][-long:].copy()
            own = slice(len(whole) - len(below) - (rows.stop - rows.start), len(whole) - len(below))
            step = _steps_of(whole, long, cell)
            if step is not None:
                this[rows] += cv2.filter2D(
                    step[own],
                    cv2.CV_32F,
                    spread,
                    anchor=(far - 1, 0),
                    borderType=cv2.BORDER_CONSTANT,
                )


def _steps_of(light: Floats32, long: int, cell: float) -> Floats32 | None:
    """The steps from left to right where two pieces meet, None without any. A line of them runs
    from top to bottom, for `long` cells up and down at least, and leans as the piece did in the
    projection it was made in."""
    less = max(1, long // 8)
    size = (light.shape[1], max(1, len(light) // less))
    step = np.diff(light, axis=1, prepend=light[:, :1])
    step = np.asarray(cv2.resize(step, size, interpolation=cv2.INTER_AREA), np.float32)
    road, reach = 2 * round(_ROAD_M / cell) + 1, 2 * round(long / less) + 1
    seams = np.zeros(step.shape, np.uint8)
    # One lean after the other, two cells further aside over the length of a seam.
    most = math.ceil(_LEANS * long)
    for lean in np.arange(-most, most + 1) / long * less:
        turns = np.array([[1, lean, -lean * size[1] / 2], [0, 1, 0]])
        back = turns * [[1, -1, -1], [1, 1, 1]]
        upright = cv2.warpAffine(step, turns, size, flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP)
        upright = cv2.blur(upright, (1, reach), borderType=cv2.BORDER_REPLICATE)
        much = np.abs(upright)
        around = (cv2.blur(much, (9, 1)) * 9 - much) / 8
        stays = np.abs(cv2.blur(upright, (road, 1), borderType=cv2.BORDER_CONSTANT)) * road
        seam = (much > _SEAM) & (much > _SEAM_ALONE * around) & (stays > much / 2)
        if seam.any():
            flags = cv2.INTER_NEAREST | cv2.WARP_INVERSE_MAP
            there = cv2.warpAffine(seam.astype(np.uint8), back, size, flags=flags)
            seams = np.maximum(seams, there).astype(np.uint8)
    if not seams.any():
        return None
    # How large it is changes along it. The cell beside it has the rest of a step between two.
    beside = cv2.dilate(seams, np.ones((1, 3), np.uint8))
    step = np.asarray(cv2.blur(step, (1, 3), borderType=cv2.BORDER_REPLICATE) * beside, np.float32)
    return np.asarray(
        cv2.resize(step, light.shape[::-1], interpolation=cv2.INTER_LINEAR), np.float32
    )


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

    def level_out(rows: slice) -> None:
        light[rows] -= np.clip(slopes(rows) @ parts[:3], -0.8, 0.8)

    side_by_side(level_out, _some(len(light)), _bytes_of(light))


def into_paper(
    painted: Floats32,
    light: Floats32,
    colour: Floats32,
    town: Floats32,
    water: Floats32,
    bare: Floats32,
    near: Floats32,
) -> Floats32:
    """The painted land with the satellite in it, more of it the more of a town a place is, and
    what the finer picture adds, `near`, as it is.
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
    lit = luma * much[2] * np.exp(much[0] * (detail - 0.03) + near)
    return np.asarray((own * (1 - share) + tame * share) * lit[..., None], np.float32)
