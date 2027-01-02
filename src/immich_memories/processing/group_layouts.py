"""Where the pictures of a group go: one answer for the plan and for the drawing.

The plan asks before it promises a group, and the drawing asks again with the pictures it opened.
Both ask here, so a picture whose faces fit in no place is known before the film counts on it.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import replace
from typing import Any

from immich_memories.photos.photo_looks import prepared_box
from immich_memories.processing.group_burst import burst
from immich_memories.processing.group_carousel import carousel
from immich_memories.processing.group_cloud import cloud
from immich_memories.processing.group_grids import (
    BURST,
    CAROUSEL,
    CELLS,
    CLOUD,
    INSET,
    INSET_BURST,
    LARGE,
    MOSAIC,
    ONE_PERSON,
    SPLIT,
    STACK,
    STILLS,
    UPRIGHT,
    WALL,
)
from immich_memories.processing.group_in_turn import quick_stills
from immich_memories.processing.group_inset import inset_run
from immich_memories.processing.group_inset_burst import inset_burst
from immich_memories.processing.group_large import large_and_small
from immich_memories.processing.group_leans import LEAN, leaning
from immich_memories.processing.group_mosaic import mosaic
from immich_memories.processing.group_person import one_person
from immich_memories.processing.group_scene import (
    MOST_ENLARGED,
    GroupMoments,
    MainPicture,
    Scene,
    ScenePicture,
    TooSmall,
)
from immich_memories.processing.group_split import split
from immich_memories.processing.group_stack import stack
from immich_memories.processing.group_wall import wall

__all__ = ["WHOLE_SCREEN", "counted_size", "decoded_box", "lay_out"]

_LAYOUTS: dict[str, Callable[..., Scene]] = {
    WALL: wall,
    MOSAIC: mosaic,
    CAROUSEL: carousel,
    STACK: stack,
    CLOUD: cloud,
    LARGE: large_and_small,
    ONE_PERSON: one_person,
    STILLS: quick_stills,
    BURST: burst,
    INSET: inset_run,
    INSET_BURST: inset_burst,
    SPLIT: split,
}
# These show every picture on the whole screen, from the first one on.
WHOLE_SCREEN = frozenset({ONE_PERSON, STILLS, BURST})
# These have places in even rows, of a shape the plan chose for its pictures.
_IN_GRIDS = frozenset({WALL, MOSAIC})
# The layouts count in the pixels of a screen whose short side is this long.
_COUNTED_SIDE = 1080
# A still is decoded at one and a half times the screen: this much of that is a little over it.
_LESS_WHOLE = 0.75


def counted_size(canvas: tuple[int, int]) -> tuple[tuple[float, float], float]:
    """The screen in the pixels the layouts count in, and how many of the film's are in one."""
    short = min(canvas)
    unit = short / _COUNTED_SIDE
    width, height = (float(_COUNTED_SIDE) if side == short else side / unit for side in canvas)
    return (width, height), unit


def decoded_box(kind: str, canvas: tuple[int, int], count: int) -> tuple[int, int]:
    """The box each of so many pictures is decoded into, but for the group's own photo."""
    if kind in WHOLE_SCREEN:
        # Only the group's photo has a move of its own that needs more than the screen's size.
        width, height = prepared_box("crop", canvas, has_faces=True)
        return round(width * _LESS_WHOLE), round(height * _LESS_WHOLE)
    # A place gets about its share of the screen, and shows a part of its picture.
    small = round(2 * (2 * canvas[0] * canvas[1] / count) ** 0.5)
    return small, small


def lay_out(
    kind: str,
    canvas: tuple[int, int],
    pictures: Sequence[ScenePicture],
    moments: GroupMoments,
    options: dict[str, Any],
    photo: MainPicture,
) -> Scene:
    """The group on a screen of `counted_size`, its `photo` first among the pictures, which are so
    many of the film's pixels wide. Raises `NoPlace` for those it can't show."""
    counted, unit = counted_size(canvas)
    pictures = [replace(row, pixels=row.pixels / unit) for row in pictures]
    cells = {"cells": options.get(CELLS, UPRIGHT)} if kind in _IN_GRIDS else {}

    def drawn(tilt: float) -> Scene:
        scene = _LAYOUTS[kind](counted, pictures, moments, options | {"tilt": tilt}, photo, **cells)
        small = [
            n
            for n, (picture, place) in enumerate(zip(pictures, scene.places, strict=True))
            if n != photo.index and place.width / place.crop.width > MOST_ENLARGED * picture.pixels
        ]
        if small:
            raise TooSmall(small)
        return scene

    return leaning(drawn, pictures, counted, options[LEAN]) if LEAN in options else drawn(0.0)
