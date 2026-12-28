"""The one place where pictures of an HDR film are mixed.

Ordinary video mixes by its values, and half of each looks halfway. PQ's and HLG's values follow
light in another way: the same sum gets too dark, and strong colours turn. So the pictures go to
ordinary video's values first, are mixed there, and come back. There 1 is white, and what is
lighter stays lighter. A drawn join gets its two shots like that, and is drawn as in any other film.
"""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from functools import lru_cache, partial
from typing import TYPE_CHECKING

import cv2
import numpy as np

from immich_memories.processing.frame_planes import frame_planes

if TYPE_CHECKING:
    from immich_memories.processing.join_canvas import Canvas

__all__ = ["Ordinary", "mix", "ordinary_values"]

# Two pictures and where to draw; gives what it drew on, or one of the pictures.
_Draw = Callable[[np.ndarray, np.ndarray, np.ndarray], np.ndarray]
_Box = tuple[slice, slice]

_WHITE, _GAMMA, _HLG, _NONE = 203.0, 2.4, 1.2, 1e-9
_PEAK = {"pq": 10_000.0, "hlg": 1000.0}
# BT.2087: the light of BT.2020 colours as BT.709 has it.
_WIDE = np.array([[0.6274, 0.3293, 0.0433], [0.0691, 0.9195, 0.0114], [0.0164, 0.088, 0.8956]])
_NARROW = np.linalg.inv(_WIDE)
_LUMA_2020, _LUMA_709 = (0.2627, 0.0593), (0.2126, 0.0722)
# Steps of the tables: finer than ten bits, so that no picture gets bands.
_FINE, _TOP = 4096, 6 * 876
# Rows of colour in one strip, and how many strips are worked on at a time.
_STRIP, _MOST_STRIPS = 128, 8


def ordinary_values(canvas: Canvas) -> Ordinary | None:
    """Where this film's pictures are mixed, or None where its own values are the ones to mix."""
    return Ordinary(canvas) if canvas.transfer in _PEAK else None


def mix(
    before: np.ndarray, after: np.ndarray, share: float, out: np.ndarray, canvas: Canvas | None
) -> None:
    """Both pictures in one, `share` of it the second."""
    space = ordinary_values(canvas) if canvas is not None and _is_hdr(before) else None
    if space is None:
        cv2.addWeighted(before, 1.0 - share, after, share, 0.0, dst=out)
        return
    if share <= 0 or share >= 1:
        np.copyto(out, before if share <= 0 else after)
        return
    there = cv2.addWeighted(space.there(before), 1.0 - share, space.there(after), share, 0.0)
    space.back(there.reshape(-1), out)


def _is_hdr(frame: np.ndarray) -> bool:
    """Whether these are a film's flat ten-bit planes; a title may come as plain RGB."""
    return frame.dtype == np.uint16 and frame.ndim == 1


class Ordinary:
    """Frames of an HDR film in ordinary video's values and back.

    There a frame is the same flat 4:2:0 picture in BT.709 and codes of ten bits, but signed and
    without a top: white is 940, and what is lighter is more.
    """

    def __init__(self, canvas: Canvas) -> None:
        assert canvas.transfer in _PEAK  # noqa: S101
        self._film, self.transfer = canvas, canvas.transfer
        self.canvas = replace(canvas, transfer=None, semi_planar=False)
        self._size = canvas.width, canvas.height
        self._half = canvas.width // 2, canvas.height // 2
        self._drawn: np.ndarray | None = None

    def there(self, frame: np.ndarray) -> np.ndarray:
        ordinary = np.empty(frame.shape, np.int16)
        planes = frame_planes(frame, *self._size, self._film.semi_planar)
        out = frame_planes(ordinary, *self._size)
        _in_strips(
            planes, out, partial(_to_ordinary, transfer=self.transfer), _greys(self.transfer)[0]
        )
        return ordinary

    def draw(
        self, draw: _Draw, before: np.ndarray, after: np.ndarray, out: np.ndarray
    ) -> np.ndarray:
        """What `draw` makes of two of the film's pictures, itself seeing only ordinary values.
        Where it leaves the first picture as it is, not a value of the film changes."""
        if not (_is_hdr(before) and _is_hdr(after)):
            return draw(before, after, out)
        old, new = self.there(before), self.there(after)
        if self._drawn is None:
            self._drawn = np.empty_like(old)
        drawn = draw(old, new, self._drawn)
        if drawn is old or drawn is new:
            return before if drawn is old else after
        box = self._changed(old, drawn)
        np.copyto(out, before)
        if box is not None:
            self.back(drawn, out, box)
        return out

    def _changed(self, old: np.ndarray, new: np.ndarray) -> _Box | None:
        """The part of the picture that differs, in pixels of the planes of colour."""
        both = (frame_planes(one, *self._size) for one in (old, new))
        light, *colours = map(cv2.absdiff, *both)
        rows, columns = np.zeros(self._half[1], bool), np.zeros(self._half[0], bool)
        for plane in colours:
            rows |= cv2.reduce(plane, 1, cv2.REDUCE_MAX)[:, 0] > 0
            columns |= cv2.reduce(plane, 0, cv2.REDUCE_MAX)[0] > 0
        rows |= (cv2.reduce(light, 1, cv2.REDUCE_MAX)[:, 0] > 0).reshape(-1, 2).any(axis=1)
        columns |= (cv2.reduce(light, 0, cv2.REDUCE_MAX)[0] > 0).reshape(-1, 2).any(axis=1)
        if not rows.any():
            return None
        ends = [np.flatnonzero(line)[[0, -1]] for line in (rows, columns)]
        down, across = (slice(max(0, int(a) - 1), int(b) + 2) for a, b in ends)
        return down, across

    def back(self, ordinary: np.ndarray, out: np.ndarray, box: _Box | None = None) -> None:
        """Into the film's own frame `out`, all of it or the part in `box`."""
        planes = _part(frame_planes(ordinary, *self._size), box)
        target = _part(frame_planes(out, *self._size, self._film.semi_planar), box)
        _in_strips(
            planes, target, partial(_to_film, transfer=self.transfer), _greys(self.transfer)[1]
        )


def _in_strips(
    planes: list[np.ndarray],
    out: list[np.ndarray],
    turn: Callable[[np.ndarray], np.ndarray],
    grey: np.ndarray,
) -> None:
    """Planes turned into the other kind of values, a few rows at a time: what a strip needs on
    the way stays small and near, and strips run side by side."""
    rows = out[1].shape[0]

    def strip(start: int) -> None:
        end = min(start + _STRIP, rows)
        # A row more on both sides: how much a colour adds is spread between rows.
        first = max(0, start - 1)
        inside = slice(start - first, end - first)
        turned = _turned(_samples(_rows(planes, slice(first, end + 1))), turn, grey)
        _store(_rows(turned, inside), _rows(out, slice(start, end)))

    workers = min(_MOST_STRIPS, cv2.getNumThreads())
    starts = range(0, rows, _STRIP)
    if workers < 2:
        for start in starts:
            strip(start)
        return
    # Asked for one by one, so that a strip that fails is heard of.
    for _done in _pool(workers).map(strip, starts):
        pass


@lru_cache(maxsize=1)
def _pool(workers: int) -> ThreadPoolExecutor:
    return ThreadPoolExecutor(workers, thread_name_prefix="picture-mix")


def _rows(planes: list[np.ndarray], rows: slice) -> list[np.ndarray]:
    """The same rows of every plane, counted in those of the planes of colour."""
    return [planes[0][2 * rows.start : 2 * rows.stop], *(plane[rows] for plane in planes[1:])]


def _samples(planes: list[np.ndarray]) -> list[np.ndarray]:
    """Luma and both colours each on their own, in codes of ten bits."""
    if len(planes) == 3:
        return planes
    # P010 keeps its ten bits at the top of each sample, and the two colours side by side.
    luma, chroma = (plane >> 6 for plane in planes)
    return [luma, *cv2.split(chroma)]


def _turned(
    planes: list[np.ndarray], turn: Callable[[np.ndarray], np.ndarray], grey: np.ndarray
) -> list[np.ndarray]:
    luma, *chroma = planes
    small = cv2.resize(luma, chroma[0].shape[::-1], interpolation=cv2.INTER_AREA)
    light, blue, red = cv2.split(turn(cv2.merge([small, *chroma])))
    # How light a pixel is comes from its own value; what its colour adds changes as slowly as the
    # film keeps colour.
    added = light - _looked_up(grey, small)
    added = cv2.resize(added, luma.shape[::-1], interpolation=cv2.INTER_LINEAR)
    return [cv2.add(_looked_up(grey, luma), added), blue, red]


def _store(turned: list[np.ndarray], out: list[np.ndarray]) -> None:
    whole = [np.floor(plane + 0.5) for plane in turned]
    if out[0].dtype != np.uint16:
        for plane, target in zip(whole, out, strict=True):
            np.copyto(target, plane, casting="unsafe")
        return
    codes = [np.clip(plane, 0, 1023).astype(np.uint16) for plane in whole]
    if len(out) == 2:
        codes = [codes[0] << 6, cv2.merge(codes[1:]) << 6]
    for plane, target in zip(codes, out, strict=True):
        np.copyto(target, plane)


def _part(planes: list[np.ndarray], box: _Box | None) -> list[np.ndarray]:
    if box is None:
        return planes
    whole = tuple(slice(2 * one.start, 2 * one.stop) for one in box)
    return [planes[0][whole], *(plane[box] for plane in planes[1:])]


def _looked_up(table: np.ndarray, codes: np.ndarray) -> np.ndarray:
    return np.take(table, codes, mode="clip")


def _to_ordinary(codes: np.ndarray, transfer: str) -> np.ndarray:
    """Y, Cb and Cr of the film, each pixel with its colour, in ordinary video's."""
    there, back = _matrices(_LUMA_2020)[0], _matrices(_LUMA_709)[1]
    rgb = cv2.transform(codes.astype(np.float32), _scaled(there, _FINE - 1))
    light = _curves(transfer)[0][np.clip(rgb + 0.5, 0, _FINE - 1).astype(np.uint16)]
    if transfer == "hlg":
        light = _bent(light, _HLG - 1)
    light = cv2.transform(light, _NARROW.astype(np.float32))
    return cv2.transform(_signed_power(light, 1 / _GAMMA), back)


def _to_film(codes: np.ndarray, transfer: str) -> np.ndarray:
    there, back = _matrices(_LUMA_709)[0], _matrices(_LUMA_2020)[1]
    video = cv2.transform(codes.astype(np.float32), there)
    light = np.maximum(cv2.transform(_signed_power(video, _GAMMA), _WIDE.astype(np.float32)), 0)
    if transfer == "hlg":
        light = _bent(light, 1 / _HLG - 1)
    # Even steps for the eye: the table goes by the fourth root of the light.
    steps = cv2.sqrt(cv2.sqrt(light)) * (_curves(transfer)[2] * (4 * _FINE - 1)) + 0.5
    rgb = _curves(transfer)[1][np.minimum(steps, 4 * _FINE - 1).astype(np.uint16)]
    return cv2.transform(rgb, back)


def _signed_power(values: np.ndarray, power: float) -> np.ndarray:
    """Colours ordinary video hasn't got are below zero, and stay there."""
    return np.copysign(cv2.pow(np.abs(values), power), values)


def _bent(light: np.ndarray, power: float) -> np.ndarray:
    """HLG's light depends on how light the whole colour is, not on each of its parts."""
    red, blue = _LUMA_2020
    whole = cv2.transform(light, np.array([[red, 1 - red - blue, blue]], np.float32))
    bend = cv2.pow(np.maximum(whole, _NONE), power)
    return light * bend.reshape(*light.shape[:2], 1)


def _scaled(matrix: np.ndarray, by: float) -> np.ndarray:
    return (matrix * by).astype(np.float32)


@lru_cache(maxsize=2)
def _matrices(shares: tuple[float, float]) -> tuple[np.ndarray, np.ndarray]:
    """From codes of ten bits to red, green and blue from 0 to 1, and back."""
    red, blue = shares
    green = 1 - red - blue
    luma = np.array([red, green, blue])
    to_codes = np.array(
        [
            luma * 876,
            (np.array([0, 0, 1]) - luma) * 448 / (1 - blue),
            (np.array([1, 0, 0]) - luma) * 448 / (1 - red),
        ]
    )
    to_rgb, black = np.linalg.inv(to_codes), np.array([64.0, 512.0, 512.0])
    there = np.column_stack([to_rgb, -to_rgb @ black])
    return there.astype(np.float32), np.column_stack([to_codes, black]).astype(np.float32)


def _light(value: np.ndarray, transfer: str) -> np.ndarray:
    """The light of a film's value, 1 being white; for HLG before it is bent."""
    if transfer == "pq":
        power = value ** (32 / 2523)
        nits = (np.maximum(power - 3424 / 4096, 0) / (2413 / 128 - 2392 / 128 * power)) ** (
            16384 / 2610
        )
        return nits * 10_000 / _WHITE
    above = (np.exp((value - 0.55991073) / 0.17883277) + 0.28466892) / 12
    # What is bent afterwards has to come out in shares of white too.
    return np.where(value <= 0.5, value**2 / 3, above) * (1000 / _WHITE) ** (1 / _HLG)


def _value(light: np.ndarray, transfer: str) -> np.ndarray:
    if transfer == "pq":
        power = (light * _WHITE / 10_000) ** (2610 / 16384)
        return ((3424 / 4096 + 2413 / 128 * power) / (1 + 2392 / 128 * power)) ** (2523 / 32)
    scene = light / (1000 / _WHITE) ** (1 / _HLG)
    above = 0.17883277 * np.log(np.maximum(12 * scene - 0.28466892, 1e-9)) + 0.55991073
    return np.where(scene <= 1 / 12, np.sqrt(3 * scene), above)


@lru_cache(maxsize=2)
def _curves(transfer: str) -> tuple[np.ndarray, np.ndarray, float]:
    """A film's values as light; light by its fourth root as values; and the root's unit."""
    values = np.arange(_FINE) / (_FINE - 1)
    most = float(_light(np.array(1.0), transfer))
    roots = np.arange(4 * _FINE) / (4 * _FINE - 1)
    return (
        _light(values, transfer).astype(np.float32),
        _value(roots**4 * most, transfer).astype(np.float32),
        most**-0.25,
    )


@lru_cache(maxsize=2)
def _greys(transfer: str) -> tuple[np.ndarray, np.ndarray]:
    """What each code of a grey is in ordinary video, and the way back."""
    values = np.clip((np.arange(1024) - 64) / 876, 0, None)
    bend = _HLG if transfer == "hlg" else 1.0
    there = 64 + 876 * _light(values, transfer) ** (bend / _GAMMA)
    video = np.clip((np.arange(_TOP + 1) - 64) / 876, 0, None)
    back = 64 + 876 * _value(video ** (_GAMMA / bend), transfer)
    return there.astype(np.float32), back.astype(np.float32)
