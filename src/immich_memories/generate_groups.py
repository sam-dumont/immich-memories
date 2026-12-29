"""Draws the plan's groups: many pictures at once, or in quick turns, around one of the film's
photos.

The photo of the film has the screen to itself for a while: a wall opens on it, a mosaic ends on
it. The others are the extra ones the film's checks let through. Every picture is
converted to the film's colour once and shrunk to about the size it is shown at, so a group holds
little more than its full-screen photo in memory.

What can't be drawn raises: an extra picture that can't be read, is too small or whose faces fit
nowhere is named (`SourceMissing`), and the group comes back without it, with as many as the others
fill places; anything else leaves the film its plain shots.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import TYPE_CHECKING

import cv2
import numpy as np

from immich_memories.analysis.dynamic.group_times import COMES, SHOWN
from immich_memories.analysis.dynamic.many_pictures import SPARE
from immich_memories.analysis.facts.framing_target import PictureFaces, picture_faces
from immich_memories.generate_beat_redraws import slot_canvas, stills_at_film_rate
from immich_memories.photos.ken_burns_moves import film_subject
from immich_memories.photos.photo_looks import prepared_box
from immich_memories.photos.photo_pipeline import (
    FilmStill,
    download_photo,
    encode_rgb_frames,
    film_still,
    source_photo_path,
)
from immich_memories.processing.drawn_file import CannotDraw
from immich_memories.processing.encoding_plan import HdrTransfer
from immich_memories.processing.group_carousel import carousel
from immich_memories.processing.group_cloud import cloud
from immich_memories.processing.group_frames import GroupPainter, blurred_canvas, group_frames
from immich_memories.processing.group_grids import (
    CAROUSEL,
    CELLS,
    CLOUD,
    INSET,
    LARGE,
    MOSAIC,
    ONE_PERSON,
    STILLS,
    UPRIGHT,
    WALL,
    frame_of,
    most_shown,
)
from immich_memories.processing.group_in_turn import quick_stills
from immich_memories.processing.group_inset import inset_run
from immich_memories.processing.group_large import large_and_small
from immich_memories.processing.group_mosaic import mosaic
from immich_memories.processing.group_person import one_person
from immich_memories.processing.group_photo import moving
from immich_memories.processing.group_scene import (
    FacesCut,
    Ground,
    GroupMoments,
    MainPicture,
    Place,
    Scene,
    ScenePicture,
    enlarged,
    full_screen,
)
from immich_memories.processing.group_wall import wall
from immich_memories.processing.hdr_utilities import WHITE_10BIT
from immich_memories.processing.join_policy import parse_taken_at

if TYPE_CHECKING:
    from pathlib import Path

    from immich_memories.api.models import Asset
    from immich_memories.generate import GenerationParams
    from immich_memories.generate_dynamic import SourceMissing, Studio, UnitToDraw
    from immich_memories.processing.assembly_config import AssemblyClip

__all__ = ["draw_group"]

logger = logging.getLogger(__name__)

_LAYOUTS: dict[str, Callable[..., Scene]] = {
    WALL: wall,
    MOSAIC: mosaic,
    CAROUSEL: carousel,
    CLOUD: cloud,
    LARGE: large_and_small,
    ONE_PERSON: one_person,
    STILLS: quick_stills,
    INSET: inset_run,
}
# These show every picture on the whole screen, from the first one on.
_WHOLE_SCREEN = frozenset({ONE_PERSON, STILLS})
# These have places in even rows, of a shape the plan chose for its pictures.
_IN_GRIDS = frozenset({WALL, MOSAIC})
# The layouts count in the pixels of a screen whose short side is this long.
_COUNTED_SIDE = 1080
# A picture is never shown at more than twice its own size.
_MOST_ENLARGED = 2.0
# A picture is kept this much larger than its place: it is seen from nearer while a wall draws back.
_SPARE = 2.2
# On the whole screen it is only ever seen a little nearer.
_SPARE_WHOLE = 1.1
# A still is decoded at one and a half times the screen: this much of that is a little over it.
_LESS_WHOLE = 0.75
# White on the scale of 10-bit luma: 64 is black, and 876 steps up is the most there is.
_BLACK, _STEPS = 64, 876


@dataclass(frozen=True, slots=True)
class Loaded:
    """One picture of the group, in the film's colour."""

    asset_id: str
    still: FilmStill
    faces: PictureFaces

    @property
    def aspect(self) -> float:
        rows, columns = self.still.pixels.shape[:2]
        return columns / rows

    @property
    def to_place(self) -> ScenePicture:
        faces = self.faces
        return ScenePicture(self.aspect, faces.faces, frozenset(faces.subject_ids), self.asset_id)


def draw_group(asked: UnitToDraw, clips: Sequence[AssemblyClip], studio: Studio) -> AssemblyClip:
    """The group as one clip, at the film's size, rate and colour."""
    from immich_memories.processing.assembly_config import AssemblyClip

    kind = asked.unit.effect or ""
    getter = GroupPictures.for_unit(studio, clips)
    canvas, fps = getter.canvas, getter.fps
    frames = math.floor(asked.seconds * fps + 1e-6)
    frame, cells = frame_of(canvas), asked.unit.options.get(CELLS, UPRIGHT)
    asked = _with_a_place(asked, kind, frame, cells)
    pictures = getter.load(asked, whole_screen=kind in _WHOLE_SCREEN)
    short = min(canvas)
    unit = short / _COUNTED_SIDE
    width, height = (float(_COUNTED_SIDE) if side == short else side / unit for side in canvas)
    counted = (width, height)
    photo = moving(
        full_screen(0, pictures[0].asset_id, pictures[0].to_place, counted),
        pictures[0].to_place,
        pictures[0].faces,
        film_subject(getter.subjects),
    )
    moments = GroupMoments(
        tuple(sorted({at for at in asked.enters[1:] if at is not None})),
        asked.leaves,
        frames / fps,
        asked.enters[0] or 0.0,
    )
    try:
        scene = _LAYOUTS[kind](
            counted,
            [row.to_place for row in pictures],
            moments,
            dict(asked.unit.options),
            photo,
            **({"cells": cells} if kind in _IN_GRIDS else {}),
        )
    except FacesCut as error:
        if 0 in error.indices:
            raise
        cut = [pictures[n].asset_id for n in error.indices]
        raise _without(cut, "has faces that fit in no place") from error
    scene = enlarged(scene, unit)
    _check_sizes(scene.places, pictures)

    like = pictures[0].still
    transfer = getter.transfer
    painter = _painter(
        pictures,
        scene,
        canvas,
        transfer,
        spare=_SPARE_WHOLE if kind in _WHOLE_SCREEN else _SPARE,
        first_too=kind == ONE_PERSON,
    )
    del pictures
    output = studio.directory / f"{asked.unit.key}_{kind}.mp4"
    encode_rgb_frames(
        lambda: group_frames(painter, scene, fps, frames),
        output,
        like.plan,
        pix_fmt=like.pix_fmt,
        vf=like.vf,
        size=canvas,
        fps=fps,
        seconds=frames / fps,
        exact=True,
    )
    if not clips:
        # A group without any shot of the film gets the rest from where it stands.
        return AssemblyClip(output, frames / fps, is_photo=True)
    # Its words are about the photo that has the screen to itself.
    about = next((clip for clip in clips if clip.asset_id == photo.key), clips[0])
    return replace(
        about,
        path=output,
        duration=frames / fps,
        rotation_override=None,
        caption_shows=(scene.alone[0], min(scene.alone[1], frames / fps)),
        gain_map_hdr=any(clip.gain_map_hdr for clip in clips),
    )


def _with_a_place(
    asked: UnitToDraw, kind: str, frame: str = UPRIGHT, cells: str = UPRIGHT
) -> UnitToDraw:
    """The group with its photo first, then by date as many others as there are places. The spare
    ones come after the rest, so they only take the places of lost pictures.

    When a picture comes in goes with its place in the group (`COMES`), not with the picture: a
    spare one that stands in for a lost one takes its beat.
    """
    rows = asked.unit.pictures
    # Spare ones never make it larger than planned.
    planned_for = len(asked.unit.options.get(COMES) or rows[1:]) + 1
    count = most_shown(kind, min(planned_for, len(rows)), frame, cells)
    main = [n for n, row in enumerate(rows) if row.options.get(SHOWN)]
    if count is None or len(main) != 1:
        raise CannotDraw("The group misses its photo, or too many of the others")
    others = [n for n in range(len(rows)) if n not in main]
    # The film's own photos first: whichever others are lost, they have no other place in it.
    planned = sorted(
        (n for n in others if not rows[n].options.get(SPARE)),
        key=lambda n: rows[n].role != "chosen",
    )
    spare = [n for n in others if rows[n].options.get(SPARE)]
    shown = sorted(
        (planned + spare)[: count - 1],
        key=lambda n: (parse_taken_at(rows[n].taken_at) or datetime.min).replace(tzinfo=None),
    )
    entries = _entries(asked, len(shown))
    kept = [*main, *shown]
    return replace(
        asked,
        unit=replace(asked.unit, pictures=tuple(rows[n] for n in kept)),
        enters=(asked.enters[main[0]], *entries),
    )


def _entries(asked: UnitToDraw, count: int) -> list[float | None]:
    """When each of the others comes in, by its place: the planned beats at the seconds they have
    now. With fewer pictures than planned, those left are spread over the same beats."""
    comes = asked.unit.options.get(COMES, ())
    planned = [comes[n * len(comes) // count] for n in range(count)] if comes else [None] * count
    known = {0.0: 0.0, **{a: b for a, b in _landed(asked) if a is not None and b is not None}}
    beats = sorted(known)
    return [
        None if at is None else float(np.interp(at, beats, [known[beat] for beat in beats]))
        for at in planned
    ]


def _landed(asked: UnitToDraw) -> Iterator[tuple[float | None, float | None]]:
    """The planned beat of every moment that still has its picture, with its second."""
    planned = (row.enters for row in asked.unit.pictures)
    yield from zip(planned, asked.enters, strict=True)
    yield asked.unit.leaves, asked.leaves


def _painter(
    pictures: Sequence[Loaded],
    scene: Scene,
    canvas: tuple[int, int],
    transfer: HdrTransfer,
    *,
    spare: float,
    first_too: bool,
) -> GroupPainter:
    """What draws the scene: the pictures at the size it needs them, and what lies behind."""

    def ground(row: Ground) -> np.ndarray:
        loaded = pictures[row.index]
        photo = full_screen(row.index, loaded.asset_id, loaded.to_place, canvas)
        pixels = loaded.still.pixels
        part = _part(pixels, photo) if row.shown and not photo.fills else pixels
        return blurred_canvas(part, canvas, transfer.value)

    photo = full_screen(0, pictures[0].asset_id, pictures[0].to_place, canvas)
    grounds = [ground(row) for row in scene.grounds]
    first = pictures[0]
    return GroupPainter(
        canvas,
        [
            # Its own photo has a move of its own where it has the screen to itself, and is seen from
            # nearer than the others.
            _shrunk(first, scene.places[0], spare) if first_too else first.still.pixels,
            *(
                _shrunk(row, place, spare)
                for row, place in zip(pictures[1:], scene.places[1:], strict=True)
            ),
        ],
        grounds,
        None if photo.fills else ground(Ground(shown=True)),
        white=white_in(transfer),
        transfer=transfer.value,
    )


def white_in(transfer: HdrTransfer) -> float:
    """How far up its scale a film with these colours has the white of a photo."""
    if transfer is HdrTransfer.NONE:
        return 1.0
    return (WHITE_10BIT[transfer.value] - _BLACK) / _STEPS


class GroupPictures:
    """Gets a group's pictures: the film's photos as it rendered them, the extra ones as vetted."""

    def __init__(self, studio: Studio, params: GenerationParams, canvas: tuple[int, int]) -> None:
        self._studio, self._params, self._canvas = studio, params, canvas
        self._photos = {clip.asset.id: clip.asset for clip in params.clips}

    @classmethod
    def for_unit(cls, studio: Studio, clips: Sequence[AssemblyClip]) -> GroupPictures:
        """For a unit drawn in place of these clips, at the film's size and rate."""
        params = stills_at_film_rate(studio.params, list(clips), studio.settings, None)
        return cls(studio, params, slot_canvas(studio.params, studio.settings))

    @property
    def canvas(self) -> tuple[int, int]:
        return self._canvas

    @property
    def fps(self) -> int:
        from immich_memories.processing.ffmpeg_prober import FILM_WITHOUT_VIDEO_FPS

        return self._params.photo_fps or FILM_WITHOUT_VIDEO_FPS

    @property
    def transfer(self) -> HdrTransfer:
        return self._params.photo_transfer or HdrTransfer.NONE

    @property
    def subjects(self) -> tuple[str, ...]:
        """Who the film is about."""
        from immich_memories.generate_photos import memory_subjects

        return memory_subjects(self._params)

    def asset(self, asset_id: str, *, extra: bool) -> Asset:
        return self._studio.pictures[asset_id].asset if extra else self._photos[asset_id]

    def load(self, asked: UnitToDraw, *, whole_screen: bool) -> list[Loaded]:
        """Every picture, the group's photo first and large, or `SourceMissing` for the extra ones
        that can't be shown. All of them are large when each has the `whole_screen`."""
        rows = asked.unit.pictures
        # A place gets about its share of the screen, and shows a part of its picture.
        small = round(2 * math.sqrt(2 * self._canvas[0] * self._canvas[1] / len(rows)))
        box = (small, small)
        if whole_screen:
            # Only the group's photo has a move of its own that needs more than the screen's size.
            width, height = prepared_box("crop", self._canvas, has_faces=True)
            box = (round(width * _LESS_WHOLE), round(height * _LESS_WHOLE))
        found = [
            self.one(
                row.asset_id,
                row.role != "chosen",
                None if n == 0 else box,
            )
            for n, row in enumerate(rows)
        ]
        missing = [row.asset_id for row, one in zip(rows, found, strict=True) if one is None]
        if missing:
            raise _without(missing, "can't be read")
        loaded = [one for one in found if one is not None]
        if len({(one.still.pixels.dtype, one.still.vf) for one in loaded}) != 1:
            raise CannotDraw("The group's pictures are not in one colour")
        return loaded

    def one(self, asset_id: str, extra: bool, box: tuple[int, int] | None) -> Loaded | None:
        """The picture at the size of the box, or of the screen without one. None for an extra
        one that can't be read; one of the film's own raises."""
        from immich_memories.generate_photos import memory_subjects
        from immich_memories.processing.shot_faces import with_face_boxes

        try:
            asset, path = self._extra(asset_id) if extra else self._photo(asset_id)
            subjects = memory_subjects(self._params)
            faces = picture_faces(with_face_boxes(asset, self._params.client), subjects)
            box = box or prepared_box("crop", self._canvas, has_faces=bool(faces.faces))
            still = self._still(path, box)
        except (KeyError, OSError, RuntimeError, ValueError):
            if not extra:
                raise
            return None
        if still is None and not extra:
            raise CannotDraw("A photo of the group can't be read")
        return None if still is None else Loaded(asset_id, still, faces)

    def _photo(self, asset_id: str) -> tuple[Asset, Path]:
        asset = self._photos[asset_id]
        path = source_photo_path(asset, self._studio.directory.parent / "photos")
        if not path.is_file():
            if self._params.client is None:
                raise CannotDraw("A photo of the group is not at hand")
            path.parent.mkdir(parents=True, exist_ok=True)
            download_photo(self._params.client.download_asset, asset, path)
        return asset, path

    def _extra(self, asset_id: str) -> tuple[Asset, Path]:
        file = self._studio.pictures[asset_id]
        return file.asset, file.path

    def _still(self, path: Path, box: tuple[int, int]) -> FilmStill | None:
        from immich_memories.processing.hardware import (
            HWAccelCapabilities,
            detect_hardware_acceleration,
        )

        hardware = self._params.config.hardware
        return film_still(
            path,
            box,
            self._studio.directory,
            film_transfer=self._params.photo_transfer or HdrTransfer.NONE,
            encoding_config=self._params.config,
            capabilities=detect_hardware_acceleration(hardware.backend)
            if hardware.enabled
            else HWAccelCapabilities(),
            output_format=self._params.output_format,
        )


def _without(asset_ids: Sequence[str], why: str) -> SourceMissing:
    """The extra pictures the group has to do without, and why, said in the log without a name."""
    from immich_memories.generate_dynamic import SourceMissing

    logger.info("A group has to do without %d of its pictures: each %s", len(asset_ids), why)
    return SourceMissing(*asset_ids, why=why)


def _check_sizes(places: Sequence[Place], pictures: Sequence[Loaded]) -> None:
    small = [
        loaded.asset_id
        for loaded, place in list(zip(pictures, places, strict=True))[1:]
        if place.width / place.crop.width > _MOST_ENLARGED * loaded.still.pixels.shape[1]
    ]
    if small:
        raise _without(small, "is too small for its place")


def _shrunk(loaded: Loaded, place: Place, spare: float) -> np.ndarray:
    """The picture at about the size its place needs it."""
    pixels = loaded.still.pixels
    by = spare * place.width / place.crop.width / pixels.shape[1]
    if by >= 1:
        return pixels
    return cv2.resize(pixels, None, fx=by, fy=by, interpolation=cv2.INTER_AREA)


def _part(pixels: np.ndarray, photo: MainPicture) -> np.ndarray:
    """What shows of the photo when it has the screen to itself."""
    rows, columns = pixels.shape[:2]
    crop = photo.crop
    top, left = round((crop.y - crop.height / 2) * rows), round((crop.x - crop.width / 2) * columns)
    return pixels[
        max(0, top) : top + round(crop.height * rows),
        max(0, left) : left + round(crop.width * columns),
    ]
