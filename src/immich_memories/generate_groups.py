"""Draws the plan's groups: a wall or a mosaic of pictures around one of the film's photos.

The photo of the film has the screen to itself for a while: a wall opens on it, a mosaic ends on
it. The other pictures are the extra ones the film's checks let through. Every picture is
converted to the film's colour once and shrunk to about the size it is shown at, so a group holds
little more than its full-screen photo in memory.

What can't be drawn raises: an extra picture that can't be read, is too small or whose faces fit
nowhere is named (`SourceMissing`), and the group comes back without it, in the largest grid the
others fill; anything else leaves the film its plain shots.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import TYPE_CHECKING

import cv2
import numpy as np

from immich_memories.analysis.dynamic.many_pictures import SHOWN, SPARE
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
from immich_memories.processing.encoding_plan import HdrTransfer
from immich_memories.processing.group_frames import GroupPainter, blurred_canvas, group_frames
from immich_memories.processing.group_grids import MOSAIC, WALL, whole_grid
from immich_memories.processing.group_mosaic import mosaic
from immich_memories.processing.group_photo import moving
from immich_memories.processing.group_scene import (
    FacesCut,
    GroupMoments,
    MainPicture,
    Place,
    Scene,
    ScenePicture,
    full_screen,
)
from immich_memories.processing.group_wall import wall
from immich_memories.processing.join_policy import parse_taken_at

if TYPE_CHECKING:
    from pathlib import Path

    from immich_memories.api.models import Asset
    from immich_memories.generate import GenerationParams
    from immich_memories.generate_dynamic import SourceMissing, Studio, UnitToDraw
    from immich_memories.processing.assembly_config import AssemblyClip

__all__ = ["draw_group"]

logger = logging.getLogger(__name__)

_LAYOUTS: dict[str, Callable[..., Scene]] = {WALL: wall, MOSAIC: mosaic}
# A picture is never shown at more than twice its own size.
_MOST_ENLARGED = 2.0
# A picture is kept this much larger than its place: it is seen from nearer while a wall draws back.
_SPARE = 2.2


@dataclass(frozen=True, slots=True)
class _Loaded:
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
        return ScenePicture(self.aspect, self.faces.faces, frozenset(self.faces.subject_ids))


def draw_group(asked: UnitToDraw, clips: Sequence[AssemblyClip], studio: Studio) -> AssemblyClip:
    """The group as one clip, at the film's size, rate and colour."""
    from immich_memories.generate_photos import memory_subjects
    from immich_memories.processing.ffmpeg_prober import FILM_WITHOUT_VIDEO_FPS

    kind = asked.unit.effect or ""
    canvas = slot_canvas(studio.params, studio.settings)
    if canvas[0] >= canvas[1]:
        raise ValueError("The layouts of a group are made for an upright film")
    params = stills_at_film_rate(studio.params, list(clips), studio.settings, None)
    fps = params.photo_fps or FILM_WITHOUT_VIDEO_FPS
    frames = math.floor(asked.seconds * fps + 1e-6)
    asked = _whole_grid(asked, kind)
    pictures = _Pictures(studio, params, canvas).load(asked)
    about = film_subject(memory_subjects(params))
    photo = moving(
        full_screen(0, pictures[0].asset_id, pictures[0].to_place, canvas),
        pictures[0].to_place,
        pictures[0].faces,
        about,
    )
    moments = GroupMoments(
        tuple(sorted({at for at in asked.enters[1:] if at is not None})), asked.leaves, frames / fps
    )
    try:
        scene = _LAYOUTS[kind](
            canvas, [row.to_place for row in pictures], moments, dict(asked.unit.options), photo
        )
    except FacesCut as error:
        if 0 in error.indices:
            raise
        cut = [pictures[n].asset_id for n in error.indices]
        raise _without(cut, "has faces that fit in no place") from error
    _check_sizes(scene.places, pictures)

    like = pictures[0].still
    lighter = (params.photo_transfer or HdrTransfer.NONE) is HdrTransfer.NONE
    painter = GroupPainter(
        canvas,
        [like.pixels, *map(_shrunk, pictures[1:], scene.places[1:])],
        blurred_canvas(like.pixels, canvas, lighter=lighter),
        None if photo.fills else blurred_canvas(_part(like.pixels, photo), canvas, lighter=lighter),
    )
    del pictures
    output = studio.directory / f"{asked.unit.key}_{kind}.mp4"
    encode_rgb_frames(
        group_frames(painter, scene, fps, frames),
        output,
        like.plan,
        pix_fmt=like.pix_fmt,
        vf=like.vf,
        size=canvas,
        fps=fps,
        seconds=frames / fps,
        exact=True,
    )
    return replace(
        clips[0],
        path=output,
        duration=frames / fps,
        rotation_override=None,
        caption_shows=(scene.alone[0], min(scene.alone[1], frames / fps)),
        gain_map_hdr=any(clip.gain_map_hdr for clip in clips),
    )


def _whole_grid(asked: UnitToDraw, kind: str) -> UnitToDraw:
    """The group with its photo first, then by date as many others as fill a grid. The spare ones
    come after the rest, so they only take the places of lost pictures."""
    rows = asked.unit.pictures
    grid = whole_grid(kind, len(rows))
    main = [n for n, row in enumerate(rows) if row.options.get(SHOWN)]
    if grid is None or len(main) != 1:
        raise ValueError("The group misses its photo, or too many of the others")
    others = [n for n in range(len(rows)) if n not in main]
    others.sort(key=lambda n: bool(rows[n].options.get(SPARE)))
    shown = sorted(
        others[: grid[0] * grid[1] - 1],
        key=lambda n: (parse_taken_at(rows[n].taken_at) or datetime.min).replace(tzinfo=None),
    )
    kept = [*main, *shown]
    return replace(
        asked,
        unit=replace(asked.unit, pictures=tuple(rows[n] for n in kept)),
        enters=tuple(asked.enters[n] for n in kept),
    )


class _Pictures:
    """Gets a group's pictures: the film's photos as it rendered them, the extra ones as vetted."""

    def __init__(self, studio: Studio, params: GenerationParams, canvas: tuple[int, int]) -> None:
        self._studio, self._params, self._canvas = studio, params, canvas
        self._photos = {clip.asset.id: clip.asset for clip in params.clips}

    def load(self, asked: UnitToDraw) -> list[_Loaded]:
        """Every picture, the group's photo first and large, or `SourceMissing` for the extra ones
        that can't be shown."""
        rows = asked.unit.pictures
        # A place gets about its share of the screen, and shows a part of its picture.
        small = round(2 * math.sqrt(2 * self._canvas[0] * self._canvas[1] / len(rows)))
        found = [
            self._one(row.asset_id, row.role != "chosen", None if n == 0 else (small, small))
            for n, row in enumerate(rows)
        ]
        missing = [row.asset_id for row, one in zip(rows, found, strict=True) if one is None]
        if missing:
            raise _without(missing, "can't be read")
        loaded = [one for one in found if one is not None]
        if len({(one.still.pixels.dtype, one.still.vf) for one in loaded}) != 1:
            raise ValueError("The group's pictures are not in one colour")
        return loaded

    def _one(self, asset_id: str, extra: bool, box: tuple[int, int] | None) -> _Loaded | None:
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
            raise ValueError("A photo of the group can't be read")
        return None if still is None else _Loaded(asset_id, still, faces)

    def _photo(self, asset_id: str) -> tuple[Asset, Path]:
        asset = self._photos[asset_id]
        path = source_photo_path(asset, self._studio.directory.parent / "photos")
        if not path.is_file():
            if self._params.client is None:
                raise ValueError("A photo of the group is not at hand")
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

    logger.info("A group is drawn without %d of its pictures: each %s", len(asset_ids), why)
    return SourceMissing(*asset_ids)


def _check_sizes(places: Sequence[Place], pictures: Sequence[_Loaded]) -> None:
    small = [
        loaded.asset_id
        for loaded, place in list(zip(pictures, places, strict=True))[1:]
        if place.width / place.crop.width > _MOST_ENLARGED * loaded.still.pixels.shape[1]
    ]
    if small:
        raise _without(small, "is too small for its place")


def _shrunk(loaded: _Loaded, place: Place) -> np.ndarray:
    """The picture at about the size its place needs it."""
    pixels = loaded.still.pixels
    by = _SPARE * place.width / place.crop.width / pixels.shape[1]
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
