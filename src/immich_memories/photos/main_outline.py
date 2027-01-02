"""How far what a photo shows reaches: its main person with whatever they ride, carry or lean on, the
hair or hat on a head, and the thing it was taken of.

A face box says nothing about legs or a bicycle, so a crop placed by heads alone cuts them where
there was room beside them. The patches already read to find the heads tell: what touches the main
head and is unlike the photo's own background belongs to that person, whatever it is. For
the thing, the background is what the photo's rim shows: people keep what they photograph off it.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import NamedTuple

import numpy as np

__all__ = ["Outline", "main_outline", "main_thing", "whole_heads"]

Box = tuple[float, float, float, float]

# Background is what lies further from a head than this many of its widths: a person with a bicycle
# reaches about five to a side, the others in the photo only have to stay out of the comparison.
_MAIN_REACHES, _OTHERS_REACH = 6, 3
# The least part of a photo that has to be background, or there is nothing to compare with.
_ENOUGH = 0.15
# A patch is compared with the background patches most like it, and is no background itself when
# it's less like them than nearly all background patches are like each other.
_NEAREST, _NEARLY_ALL = 3, 95
# Loose patches at either end, and how many heads wide a person can be before it's the scenery.
_LOOSE = 0.04
_WIDEST = 12


def main_thing(features: np.ndarray, heads: Sequence[Box] = ()) -> Box | None:
    """The box around the largest thing unlike the photo's rim, an animal as well as a boat, a
    flower or the people on it; a speck where nothing stands out, None where not even that does."""
    import cv2

    rim = _rim(features, heads)
    if rim.sum() < _NEAREST:
        return None
    marked = _unlike(features, rim)
    count, pieces = cv2.connectedComponents(marked.astype(np.uint8), connectivity=4)
    if count < 2:
        return None
    thing = pieces == 1 + int(np.argmax(np.bincount(pieces.ravel())[1:]))
    first, last = _ends(thing.sum(0))
    upper, lower = _ends(thing.sum(1))
    return first, upper, last, lower


def whole_heads(features: np.ndarray, heads: Sequence[Box]) -> tuple[Box, ...]:
    """Each of these heads with the hair, hat or helmet above it: up to where the photo looks like
    its rim again, and no further than the head is high."""
    rows, columns = features.shape[:2]
    rim = _rim(features, heads)
    if rim.sum() < _NEAREST:
        return tuple(heads)
    marked = _unlike(features, rim)
    whole = []
    for left, top, right, bottom in heads:
        across = slice(int(left * columns), math.ceil(right * columns))
        row = min(int(top * rows), rows - 1)
        while row >= 0 and marked[row, across].mean() >= 0.5:
            row -= 1
        highest = max(0.0, top - (bottom - top))
        whole.append((left, min(top, max(highest, (row + 1) / rows)), right, bottom))
    return tuple(whole)


def _rim(features: np.ndarray, heads: Sequence[Box]) -> np.ndarray:
    """The outermost patches of a photo, without those a head is on."""
    rows, columns = features.shape[:2]
    rim = np.ones((rows, columns), bool)
    rim[1:-1, 1:-1] = False
    for left, top, right, bottom in heads:
        rim[
            int(top * rows) : math.ceil(bottom * rows),
            int(left * columns) : math.ceil(right * columns),
        ] = False
    return rim


class Outline(NamedTuple):
    """The box around a whole person, and which head is theirs."""

    head: Box
    around: Box


def main_outline(features: np.ndarray, main: Box, others: Sequence[Box]) -> Outline | None:
    """The outline of the person whose head is ``main``; None when the photo can't tell.

    ``features`` holds one unit vector per patch. A close-up has no background to compare with.
    """
    rows, columns = features.shape[:2]
    behind = _background((rows, columns), main, others)
    if behind.sum() < _ENOUGH * behind.size:
        return None
    reach = _touching(_unlike(features, behind), main)
    left, top, right, bottom = main
    # Nobody reaches far above their own head; the patches there are sky the head has touched.
    reach[: max(0, int((top - (bottom - top) / 2) * rows))] = False
    if not reach.any():
        return None
    first, last = _ends(reach.sum(0))
    upper, lower = _ends(reach.sum(1))
    if last - first > _WIDEST * (right - left):
        return None
    return Outline(main, (min(first, left), min(upper, top), max(last, right), max(lower, bottom)))


def _background(shape: tuple[int, int], main: Box, others: Sequence[Box]) -> np.ndarray:
    rows, columns = shape
    across = (np.arange(columns) + 0.5) / columns
    behind = np.ones((rows, columns), bool)
    for head, widths in ((main, _MAIN_REACHES), *((other, _OTHERS_REACH) for other in others)):
        reach = widths * max(head[2] - head[0], 1 / columns)
        behind[:, np.abs(across - (head[0] + head[2]) / 2) < reach] = False
    return behind


def _unlike(features: np.ndarray, behind: np.ndarray) -> np.ndarray:
    """The patches unlike anything in the background."""
    known = features[behind]
    down, across = np.nonzero(behind)
    alike = known @ known.T
    # A patch's neighbours show the same thing, so they say nothing about how usual it is.
    beside = (np.abs(down[:, None] - down) <= 1) & (np.abs(across[:, None] - across) <= 1)
    alike[beside] = -1
    usual = np.percentile(1 - _closest(alike), _NEARLY_ALL)
    apart = 1 - _closest(features.reshape(-1, features.shape[2]) @ known.T)
    return (apart > usual).reshape(behind.shape)


def _closest(alike: np.ndarray) -> np.ndarray:
    return np.sort(alike, axis=1)[:, -_NEAREST:].mean(1)


def _touching(marked: np.ndarray, head: Box) -> np.ndarray:
    """The marked patches in one piece with a head."""
    import cv2

    rows, columns = marked.shape
    down, across = (
        slice(min(int(low * side), side - 1), max(int(low * side) + 1, math.ceil(high * side)))
        for low, high, side in ((head[1], head[3], rows), (head[0], head[2], columns))
    )
    marked[down, across] = True
    _, pieces = cv2.connectedComponents(marked.astype(np.uint8), connectivity=4)
    return pieces == pieces[down, across][0, 0]


def _ends(patches: np.ndarray) -> tuple[float, float]:
    """Where a person starts and ends along a side, without the loose patches."""
    share = np.cumsum(patches) / patches.sum()
    low, high = np.searchsorted(share, (_LOOSE, 1 - _LOOSE))
    return float(low / len(patches)), float((high + 1) / len(patches))
