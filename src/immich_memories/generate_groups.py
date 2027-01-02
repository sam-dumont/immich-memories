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
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

import cv2
import numpy as np

from immich_memories.analysis.dynamic.group_places import shown_rows
from immich_memories.analysis.dynamic.group_times import COMES
from immich_memories.analysis.dynamic.rules import TIME_PASSES
from immich_memories.analysis.facts.framing_target import PictureFaces, picture_faces
from immich_memories.generate_beat_redraws import slot_canvas, stills_at_film_rate
from immich_memories.generate_group_motion import MovingTile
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
from immich_memories.processing.encoding_plan import HdrTransfer, intermediate_encoding_plan
from immich_memories.processing.group_burst import steadied
from immich_memories.processing.group_frames import GroupPainter, blurred_canvas, group_frames
from immich_memories.processing.group_grids import BURST, ONE_PERSON, STILLS, frame_of
from immich_memories.processing.group_layouts import (
    WHOLE_SCREEN,
    counted_size,
    decoded_box,
    lay_out,
)
from immich_memories.processing.group_photo import moving
from immich_memories.processing.group_scene import (
    Ground,
    GroupMoments,
    MainPicture,
    NoPlace,
    Place,
    Scene,
    ScenePicture,
    enlarged,
    full_screen,
)
from immich_memories.processing.picture_mix import OrdinaryRgb
from immich_memories.processing.probe_cache import ProbeCache

if TYPE_CHECKING:
    from pathlib import Path

    from immich_memories.api.models import Asset
    from immich_memories.generate import GenerationParams
    from immich_memories.generate_dynamic import SourceMissing, Studio, UnitToDraw
    from immich_memories.processing.assembly_config import AssemblyClip

__all__ = ["draw_group"]

logger = logging.getLogger(__name__)

# A picture is kept this much larger than its place: it is seen from nearer while a wall draws back.
_SPARE = 2.2
# On the whole screen it is only ever seen a little nearer.
_SPARE_WHOLE = 1.1


@dataclass(frozen=True, slots=True)
class Loaded:
    """One picture of the group, in the film's colour."""

    asset_id: str
    still: FilmStill
    faces: PictureFaces
    scale_mode: str | None = None
    motion: MovingTile | None = None

    @property
    def aspect(self) -> float:
        rows, columns = self.still.pixels.shape[:2]
        return columns / rows

    @property
    def to_place(self) -> ScenePicture:
        faces = self.faces
        return ScenePicture(
            self.aspect,
            faces.faces,
            frozenset(faces.subject_ids),
            self.asset_id,
            thing=faces.thing,
            scale_mode=self.scale_mode,
        )


def _scene(
    asked: UnitToDraw, getter: GroupPictures, pictures: Sequence[Loaded], seconds: float
) -> Scene:
    """Lay out the group once, before any of the moving tiles start playing."""
    kind = asked.unit.effect or ""
    canvas = getter.canvas
    counted, unit = counted_size(canvas)
    photo = moving(
        full_screen(0, pictures[0].asset_id, pictures[0].to_place, counted),
        pictures[0].to_place,
        pictures[0].faces,
        film_subject(getter.subjects),
    )
    moments = GroupMoments(
        tuple(sorted({at for at in asked.enters[1:] if at is not None})),
        asked.leaves,
        seconds,
        asked.enters[0] or 0.0,
    )
    look = dict(asked.unit.options)
    if kind == BURST:
        look["shifts"] = steadied([row.still.pixels for row in pictures])
    try:
        scene = lay_out(
            kind,
            canvas,
            [replace(row.to_place, pixels=row.still.pixels.shape[1]) for row in pictures],
            moments,
            look,
            photo,
        )
    except NoPlace as error:
        if 0 in error.indices:
            raise CannotDraw(f"The group's own photo {error.why}") from error
        raise _without([pictures[n].asset_id for n in error.indices], error.why) from error
    return enlarged(scene, unit)


def draw_group(asked: UnitToDraw, clips: Sequence[AssemblyClip], studio: Studio) -> AssemblyClip:
    """The group as one clip, at the film's size, rate and colour."""
    from immich_memories.processing.assembly_config import AssemblyClip

    kind = asked.unit.effect or ""
    getter = GroupPictures.for_unit(studio, clips)
    canvas, fps = getter.canvas, getter.fps
    frames = math.floor(asked.seconds * fps + 1e-6)
    asked = _with_a_place(asked, frame_of(canvas))
    pictures = getter.load(asked)
    scene = _scene(asked, getter, pictures, frames / fps)
    key = pictures[0].asset_id
    like = pictures[0].still
    transfer = getter.transfer
    painter = _painter(
        pictures,
        scene,
        canvas,
        transfer,
        spare=_SPARE_WHOLE if kind in WHOLE_SCREEN else _SPARE,
        first_too=kind == ONE_PERSON,
    )
    motion = {i: row.motion for i, row in enumerate(pictures) if row.motion is not None}
    del pictures
    output = studio.directory / f"{asked.unit.key}_{kind}.mp4"
    encode_rgb_frames(
        lambda: group_frames(
            painter, scene, fps, frames, {i: tile.play(frames) for i, tile in motion.items()}
        ),
        output,
        like.plan,
        pix_fmt=like.pix_fmt,
        vf=like.vf,
        size=canvas,
        fps=fps,
        seconds=frames / fps,
        exact=True,
        sound=motion[0].sound if 0 in motion else None,
    )
    if not clips:
        # A group without any shot of the film gets the rest from where it stands.
        return AssemblyClip(output, frames / fps, is_photo=True)
    # Its words are about the photo that has the screen to itself.
    about = next((clip for clip in clips if clip.asset_id == key), clips[0])
    # In a run of days the film's photo closes the group instead of opening it.
    caption = (
        scene.stands if kind == STILLS and asked.unit.options.get(TIME_PASSES) else scene.alone
    )
    return replace(
        about,
        path=output,
        duration=frames / fps,
        rotation_override=None,
        caption_shows=(caption[0], min(caption[1], frames / fps)),
        gain_map_hdr=any(clip.gain_map_hdr for clip in clips),
    )


def _with_a_place(asked: UnitToDraw, frame: str) -> UnitToDraw:
    """The group with the pictures it shows. When one comes in goes with its place in the group
    (`COMES`), not with the picture: a spare one that stands in for a lost one takes its beat."""
    shown = shown_rows(asked.unit, frame)
    if shown is None:
        raise CannotDraw("The group misses its photo, or too many of the others")
    rows, entries = asked.unit.pictures, _entries(asked, len(shown) - 1)
    return replace(
        asked,
        unit=replace(asked.unit, pictures=tuple(rows[n] for n in shown)),
        enters=(asked.enters[shown[0]], *entries),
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
    """What draws the scene: the pictures at the size it needs them, and what lies behind. An HDR
    film's are drawn in ordinary video's values, or everything that fades gets too dark."""
    space = None if transfer is HdrTransfer.NONE else OrdinaryRgb(transfer.value)

    def ordinary(pixels: np.ndarray) -> np.ndarray:
        return pixels if space is None else space.there(pixels)

    def ground(row: Ground) -> np.ndarray:
        loaded = pictures[row.index]
        pixels = loaded.still.pixels
        if row.shown and loaded.scale_mode == "fit":
            # The painter blends HDR frames in signed, ordinary-light values.
            dtype = pixels.dtype if space is None else np.int16
            return np.zeros((canvas[1], canvas[0], 3), dtype=dtype)
        photo = full_screen(row.index, loaded.asset_id, loaded.to_place, canvas)
        part = _part(pixels, photo) if row.shown and not photo.fills else pixels
        return blurred_canvas(ordinary(part), canvas)

    photo = full_screen(0, pictures[0].asset_id, pictures[0].to_place, canvas)
    grounds = [ground(row) for row in scene.grounds]
    first = pictures[0]
    return GroupPainter(
        canvas,
        [
            # Its own photo has a move of its own where it has the screen to itself, and is seen from
            # nearer than the others.
            ordinary(_shrunk(first, scene.places[0], spare) if first_too else first.still.pixels),
            *(
                ordinary(_shrunk(row, place, spare))
                for row, place in zip(pictures[1:], scene.places[1:], strict=True)
            ),
        ],
        grounds,
        None if photo.fills else ground(Ground(shown=True)),
        film=None if space is None else space.back,
    )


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

    def load(self, asked: UnitToDraw) -> list[Loaded]:
        """Every picture, the group's photo first and large, or `SourceMissing` for the extra ones
        that can't be shown. All of them are large when each has the whole screen."""
        rows = asked.unit.pictures
        box = decoded_box(asked.unit.effect or "", self._canvas, len(rows))
        moving = self._studio.motion if asked.unit.repeated else {}
        found = [
            self._moving(moving[row.asset_id], self._canvas if n == 0 else box)
            if row.asset_id in moving
            else self.one(row.asset_id, row.asset_id not in self._photos, None if n == 0 else box)
            for n, row in enumerate(rows)
        ]
        missing = [row.asset_id for row, one in zip(rows, found, strict=True) if one is None]
        if missing:
            raise _without(missing, "can't be read")
        loaded = [
            replace(one, scale_mode=self._params.scale_mode) for one in found if one is not None
        ]
        if len({(one.still.pixels.dtype, one.still.vf) for one in loaded}) != 1:
            raise CannotDraw("The group's pictures are not in one colour")
        return loaded

    def _moving(self, clip: AssemblyClip, box: tuple[int, int]) -> Loaded:
        plan = intermediate_encoding_plan(self._studio.settings.encoding_plan)
        tile = MovingTile(clip, ProbeCache().get(clip.path), plan, box, self.fps)
        return Loaded(clip.asset_id, tile.first(), clip.known_faces, motion=tile)

    def one(self, asset_id: str, extra: bool, box: tuple[int, int] | None) -> Loaded | None:
        """The picture at the size of the box, or of the screen without one. None for an extra
        one that can't be read; one of the film's own raises."""
        from immich_memories.generate_photos import memory_subjects
        from immich_memories.processing.shot_faces import with_face_boxes

        try:
            asset, path = self._extra(asset_id) if extra else self._photo(asset_id)
            subjects = memory_subjects(self._params)
            there = with_face_boxes(asset, self._params.client)
            faces = picture_faces(self._params.heads.with_thing(there, self._params), subjects)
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
