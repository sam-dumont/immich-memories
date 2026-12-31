"""One wall of a film may show the face of the person most of it is about, one from every part of the
film's time, around a late photo of them.

It is a wall as any other, in places of the same sizes, and there is one in a film or none: where
a part of the time has no clear face, a smaller wall has longer parts, and without one for the
smallest wall the film's other groups go on as they do.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import datetime
from typing import Any

from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.cut import SettledCut
from immich_memories.analysis.dynamic.fit import fit_units
from immich_memories.analysis.dynamic.group_choice import Layout, layouts, shape_of_film
from immich_memories.analysis.dynamic.group_looks import Looks
from immich_memories.analysis.dynamic.many_pictures import group_unit, many_pictures
from immich_memories.analysis.dynamic.rules import TIME_PASSES, wall_clock
from immich_memories.analysis.dynamic.units import Picture, Unit
from immich_memories.analysis.structure.group_material import ExtraPicture, FilmPhoto
from immich_memories.processing.group_grids import WALL
from immich_memories.processing.group_wall import HEADS

__all__ = ["FaceWall", "face_wall"]


class FaceWall:
    """Makes the film's one wall of faces."""

    # It has no picture of its own in mind: the film looks for the faces.
    extra_pictures: tuple[str, ...] | None = ()

    def __init__(self, orientation: str | None) -> None:
        self._frame = shape_of_film(orientation)

    def units(self, cut: SettledCut) -> Iterator[Unit]:
        """The largest wall that fits the film, around the latest photo there is for it."""
        heads = cut.material.heads
        dates = [taken for shot in cut.shots if (taken := wall_clock(shot.taken_at))]
        if not heads or self._frame is None or min(dates) == max(dates):
            return
        faces = [extra for extra in cut.material.extras if extra.asset_id in heads]
        late = sorted(
            (photo for photo in cut.material.photos if photo.asset_id in heads),
            key=lambda photo: (photo.starred, -photo.position),
        )
        ways = ((count, way) for way in layouts(WALL, self._frame) for count in way.counts)
        for count, layout in sorted(ways, key=lambda one: -one[0]):
            for photo in late:
                chosen = _one_of_each_part(faces, photo, count, (min(dates), max(dates)))
                if chosen and layout.takes(photo.shape, (), empty=photo.empty):
                    unit = _unit(cut, photo, chosen, layout)
                    if fit_units(cut, (), cut.beat_seconds, proposed=(unit,)).effects:
                        yield unit
                        return


def _one_of_each_part(
    faces: list[ExtraPicture], photo: FilmPhoto, count: int, period: tuple[datetime, datetime]
) -> list[ExtraPicture]:
    """The best face of each of so many equal parts of the film's time but the last, which is the
    photo's; none when a part has no face or the photo is from an earlier one."""
    since, until = period

    def part(taken: datetime) -> int:
        return min(count - 1, int((taken.replace(tzinfo=None) - since) / (until - since) * count))

    best: dict[int, ExtraPicture] = {}
    for face in faces:
        if face.taken.replace(tzinfo=None) >= since:
            best.setdefault(part(face.taken), face)
    if part(photo.taken) != count - 1 or not best.keys() >= set(range(count - 1)):
        return []
    return [best[number] for number in range(count - 1)]


def _unit(cut: SettledCut, photo: FilmPhoto, faces: list[ExtraPicture], layout: Layout) -> Unit:
    shown = [photo.asset_id, *(face.asset_id for face in faces)]
    look: dict[str, Any] = Looks(cut.seed).look(WALL, 0) | {
        TIME_PASSES: True,
        HEADS: {key: list(cut.material.heads[key]) for key in shown},
    }
    unit = group_unit(
        WALL, Picture(photo.asset_id, starred=photo.starred), faces, look, layout=layout
    )
    # As in a run through time, it ends on the film's own photo; the faces lead up to it.
    return replace(unit, pictures=(*unit.pictures[1:], unit.pictures[0]))


def face_wall(film: FilmContext) -> FaceWall | None:
    """The maker for this film; None where a group can't be drawn."""
    return FaceWall(film.orientation) if many_pictures(film) else None
