"""Finds a photo with an opening in it that the film can go through into its next photo.

Only photos that follow each other in the film are looked at, of two scenes, from the previews the
run already has. Each condition stands for itself, and what can't be told is no join: the first
photo has an opening onto a lit view, with a clear edge at the bottom and nobody in it, and a level
line such as a horizon runs over that view and over the next photo at about the same height.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from functools import partial
from itertools import pairwise

import cv2
import numpy as np

from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.cost import runs_on
from immich_memories.analysis.dynamic.cut import SettledCut
from immich_memories.analysis.dynamic.finds import (
    Box,
    Finder,
    FoundJoin,
    through_an_opening,
    two_scenes,
)
from immich_memories.analysis.dynamic.shared_joins import may_join
from immich_memories.photos.openings import level_line, opening_on
from immich_memories.processing.drawn_joins import OPENING

__all__ = ["OpenedPhoto", "goes_through"]

logger = logging.getLogger(__name__)

# How different the photo is right under the opening from right above its lower edge. A railing is
# at 40 and more; a floor that goes on through a doorway at 20 and less.
_CLEAR_SILL = 25.0
# How much of somebody shows in the opening before they count as seen there.
_SEEN = 0.12
# Points along an outline that a plan keeps. They stay within a thousandth of the photo.
_CLOSE = 0.0005


@dataclass(frozen=True, slots=True)
class OpenedPhoto:
    """A photo's upright pixels in BGR, and where people are on it: None when nobody can say."""

    picture: np.ndarray
    people: Callable[[], Sequence[Box] | None]


def goes_through(film: FilmContext) -> Finder:
    """The finder, for a film of any shape: the drawing knows how the film frames the two."""
    return partial(_find, film)


def _find(film: FilmContext, cut: SettledCut) -> Iterator[FoundJoin]:
    pairs = [
        (before.asset_id, after.asset_id)
        for before, after in pairwise(cut.shots)
        if not (before.moving or after.moving)
        and may_join(cut, before, after)
        and two_scenes(before, after)
    ]
    if not pairs or (film.machine is not None and not runs_on(OPENING, film.machine())):
        return
    started = time.monotonic()
    found = [join for pair in pairs if (join := _through(cut, *pair)) is not None]
    logger.info(
        "Looked for an opening to go through on %d photo(s): %d fit (%.0f s)",
        len(pairs),
        len(found),
        time.monotonic() - started,
    )
    yield from found


def _through(cut: SettledCut, before: str, after: str) -> FoundJoin | None:
    first = cut.photo(before)
    seen = None if first is None else opening_on(first.picture)
    if first is None or seen is None or seen.line is None or seen.sill < _CLEAR_SILL:
        return None
    second = cut.photo(after)
    if second is None:
        return None
    line = level_line(second.picture, near=sum(seen.line) / 2)
    if line is None:
        return None
    people = first.people()
    if people is None or any(_seen_in(box, seen.outline) for box in people):
        return None
    return through_an_opening(
        before, after, _fewer_points(seen.outline), (seen.line, line), people=people
    )


def _seen_in(box: Box, outline: np.ndarray, size: int = 400) -> bool:
    left, top, right, bottom = (round(min(max(side, 0), 1) * size) for side in box)
    if right <= left or bottom <= top:
        return False
    inside = np.zeros((size, size), np.uint8)
    cv2.fillPoly(inside, [np.round(outline * size).astype(np.int32)], 1)
    return float(inside[top:bottom, left:right].mean()) > _SEEN


def _fewer_points(outline: np.ndarray) -> list[tuple[float, float]]:
    kept = cv2.approxPolyDP(outline.astype(np.float32)[:, None], _CLOSE, closed=True)[:, 0]
    return [(float(x), float(y)) for x, y in kept]
