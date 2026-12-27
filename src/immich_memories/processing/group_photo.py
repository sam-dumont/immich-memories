"""The slow move of a group's own photo while it has the screen to itself: the one the film gives it
as a shot of its own, so nobody sees where the group starts or ends."""

from __future__ import annotations

from dataclasses import replace
from functools import partial

from immich_memories.analysis.facts.framing_target import PictureFaces
from immich_memories.photos.ken_burns_moves import FilmSubject, planned_move
from immich_memories.photos.renderer import crop_window, eased
from immich_memories.processing.group_scene import (
    Crop,
    MainPicture,
    ScenePicture,
    holds,
    main_faces,
)

__all__ = ["moving"]

# Where the film's move would push a face off the screen: a slow zoom that stays on the middle, of
# a photo shown whole or cut to fit.
_IN_PLACE_WHOLE, _IN_PLACE = 1.05, 1.04
# A wall is first seen from a little nearer than its photo is large, so a little less shows of it.
_SEEN_NEARER = 0.92


def moving(
    photo: MainPicture, picture: ScenePicture, faces: PictureFaces, film: FilmSubject
) -> MainPicture:
    """The photo with its move. The same photo in the same film always has the same one."""
    if not photo.fills:
        return replace(photo, moves=_in_place(_IN_PLACE_WHOLE))
    shown = tuple(face for box in faces.faces if (face := photo.crop.within(box)).area > 0)
    # Only the way it goes is asked for: its length and rate don't change that.
    move = planned_move(
        photo.key,
        PictureFaces(shown, faces.subject_ids),
        film,
        fps=30,
        duration=1.0,
        portrait=picture.aspect < 1,
    )
    start, end = (
        Crop(x, y, size, size)
        for x, y, size in (crop_window(replace(move, easing="linear"), at) for at in (0.0, 1.0))
    )
    moved = replace(photo, moves=(start, end), eases=partial(eased, move.easing))
    return moved if _keeps_faces(moved, picture) else replace(moved, moves=_in_place(_IN_PLACE))


def _in_place(zoom: float) -> tuple[Crop, Crop]:
    return Crop(), Crop(width=1 / zoom, height=1 / zoom)


def _keeps_faces(photo: MainPicture, picture: ScenePicture) -> bool:
    seen = Crop(width=_SEEN_NEARER, height=_SEEN_NEARER)
    start, end = photo.moves
    ways = (start, start.towards(end, 0.5), end)
    return all(
        holds(photo.crop.part(way).part(seen), face) for way in ways for face in main_faces(picture)
    )
