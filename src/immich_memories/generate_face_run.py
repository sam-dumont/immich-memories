"""Draws the run of a person's faces (`processing.face_run`) as one clip, a photo at a time: a run
is up to 60 photos, and only the one on the screen is held in memory."""

from __future__ import annotations

import logging
import math
from collections.abc import Callable, Iterator, Sequence
from dataclasses import replace
from itertools import repeat
from typing import TYPE_CHECKING

import numpy as np

from immich_memories.analysis.dynamic.group_times import SHOWN
from immich_memories.generate_groups import GroupPictures, Loaded
from immich_memories.photos.ken_burns_moves import film_subject
from immich_memories.photos.photo_pipeline import encode_rgb_frames
from immich_memories.processing.drawn_file import CannotDraw
from immich_memories.processing.face_run import (
    FACES,
    OPENS,
    Face,
    FaceRun,
    Window,
    apart_on,
    run_of,
)
from immich_memories.processing.group_curves import FRAME
from immich_memories.processing.group_photo import moving
from immich_memories.processing.group_scene import full_screen

if TYPE_CHECKING:
    from immich_memories.generate_dynamic import Studio, UnitToDraw
    from immich_memories.processing.assembly_config import AssemblyClip

__all__ = ["draw_face_run"]

logger = logging.getLogger(__name__)

# A photo is decoded a little larger than its face needs, and the last one large enough to fill the
# screen as well.
_SPARE, _WHOLE = 1.1, 1.5


def draw_face_run(asked: UnitToDraw, clips: Sequence[AssemblyClip], studio: Studio) -> AssemblyClip:
    """The run as one clip, at the film's size, rate and colour."""
    places = {key: Face.from_record(row) for key, row in asked.unit.options[FACES].items()}
    rows = asked.unit.pictures
    if not clips or not rows[-1].options.get(SHOWN) or len(rows) < 2:
        raise CannotDraw("The run of faces misses its photo")
    pictures = GroupPictures.for_unit(studio, clips)
    canvas, fps = pictures.canvas, pictures.fps
    frames = math.floor(asked.seconds * fps + 1e-6)
    opens = asked.enters[-1] or 0.0
    shown = run_of(len(rows) - 1, round(opens / FRAME))
    faces = [places[rows[number].asset_id] for number, _ in shown]
    main = _loaded(pictures, rows[-1].asset_id, places[rows[-1].asset_id], extra=False)
    assert main is not None  # noqa: S101 - one of the film's own raises instead
    run = FaceRun([*faces, places[main.asset_id]], canvas, pictures.transfer)
    until = math.ceil((opens - 1e-6) * fps)
    starts = np.cumsum([0, *(stays for _, stays in shown)])[:-1] * FRAME
    on_screen = np.searchsorted(starts, np.arange(until) / fps + 1e-6, side="right") - 1

    def photo_of(now: int) -> np.ndarray | None:
        loaded = _loaded(pictures, rows[shown[now][0]].asset_id, faces[now], extra=True)
        if loaded is None or loaded.still.pixels.dtype != main.still.pixels.dtype:
            return None
        return loaded.still.pixels

    def drawn() -> Iterator[np.ndarray]:
        yield from _in_turn(run, photo_of, np.bincount(on_screen, minlength=len(shown)).tolist())
        opening = run.opening(main.still.pixels, _window(main, pictures))
        for n in range(until, frames):
            yield opening(n / fps - opens)

    output = studio.directory / f"{asked.unit.key}_{asked.unit.effect}.mp4"
    encode_rgb_frames(
        drawn(),
        output,
        main.still.plan,
        pix_fmt=main.still.pix_fmt,
        vf=main.still.vf,
        size=canvas,
        fps=fps,
        seconds=frames / fps,
        exact=True,
    )
    about = next((clip for clip in clips if clip.asset_id == main.asset_id), clips[0])
    return replace(
        about,
        path=output,
        duration=frames / fps,
        rotation_override=None,
        caption_shows=(min(opens + OPENS, frames / fps), frames / fps),
        gain_map_hdr=any(clip.gain_map_hdr for clip in clips),
    )


def _in_turn(
    run: FaceRun, photo_of: Callable[[int], np.ndarray | None], stays: Sequence[int]
) -> Iterator[np.ndarray]:
    """Each face for its number of frames; where a photo can't be read, the one before it stays."""
    face = None
    for number, frames in enumerate(stays):
        if not frames:
            continue
        photo = photo_of(number)
        if photo is not None:
            face = run.face(number, photo)
        elif face is None:
            raise CannotDraw("The first face of the run can't be read")
        else:
            logger.info("A face of the run can't be read: the one before it stays")
        yield from repeat(face, frames)


def _loaded(pictures: GroupPictures, asset_id: str, face: Face, *, extra: bool) -> Loaded | None:
    """The photo, decoded as large as its face is shown."""
    asset = pictures.asset(asset_id, extra=extra)
    width, height = asset.width, asset.height
    if not (width and height):
        return pictures.one(asset_id, extra, None)
    (left, down), (right, further_down) = face.eyes
    apart = abs(complex((right - left) * width, (further_down - down) * height))
    canvas = pictures.canvas
    by = _SPARE * apart_on(canvas) / apart if apart else 1.0
    if not extra:
        by = max(by, _WHOLE * max(canvas[0] / width, canvas[1] / height))
    by = min(1.0, by)
    return pictures.one(asset_id, extra, (math.ceil(width * by), math.ceil(height * by)))


def _window(main: Loaded, pictures: GroupPictures) -> Window:
    """What the film shows of the photo on a screen of its own."""
    width, height = map(float, pictures.canvas)
    photo = moving(
        full_screen(0, main.asset_id, main.to_place, (width, height)),
        main.to_place,
        main.faces,
        film_subject(pictures.subjects),
    )
    crop = photo.crop
    return crop.x - crop.width / 2, crop.y - crop.height / 2, crop.width, crop.height
