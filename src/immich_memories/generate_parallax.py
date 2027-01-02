"""Replace a single ordinary photo move with the one its HEIC depth image allows."""

from __future__ import annotations

import math
from collections.abc import Iterator, Sequence
from dataclasses import replace
from typing import TYPE_CHECKING

import cv2
import numpy as np

from immich_memories.analysis.facts.framing_target import picture_faces
from immich_memories.generate_groups import GroupPictures, Loaded
from immich_memories.generate_photos import downloaded_original
from immich_memories.photos.parallax import Parallax, may_have_depth
from immich_memories.photos.photo_looks import prepared_box
from immich_memories.photos.photo_pipeline import (
    download_photo,
    encode_rgb_frames,
    film_still,
    source_photo_path,
)
from immich_memories.processing.drawn_file import CannotDraw
from immich_memories.processing.encoding_plan import HdrTransfer
from immich_memories.processing.group_frames import blurred_canvas
from immich_memories.processing.group_scene import full_screen
from immich_memories.processing.hardware import HWAccelCapabilities, detect_hardware_acceleration
from immich_memories.processing.picture_mix import OrdinaryRgb
from immich_memories.processing.shot_faces import with_face_boxes

if TYPE_CHECKING:
    from pathlib import Path

    from immich_memories.api.models import Asset
    from immich_memories.generate_dynamic import Studio, UnitToDraw
    from immich_memories.processing.assembly_config import AssemblyClip
    from immich_memories.processing.group_scene import Crop


def _original(asset: Asset, studio: Studio) -> Path:
    directory = studio.directory.parent
    path = downloaded_original(asset, directory)
    if path is not None:
        return path
    # A previously prepared clip may have come from the bank.
    if studio.params.client is None:
        raise CannotDraw("The original photo is unavailable")
    path = source_photo_path(asset, directory / "photos")
    path.parent.mkdir(parents=True, exist_ok=True)
    download_photo(studio.params.client.download_asset, asset, path)
    return path


def draw_parallax(asked: UnitToDraw, clips: Sequence[AssemblyClip], studio: Studio) -> AssemblyClip:
    """Use the original already downloaded for the plain move, when it is still at hand."""
    from immich_memories.photos.depth import own_depth

    (clip,) = clips
    getter = GroupPictures.for_unit(studio, clips)
    key = asked.unit.key
    asset = getter.asset(key, extra=False)
    if not may_have_depth(asset):
        raise CannotDraw("The photo cannot use its original depth image")
    path = _original(asset, studio)
    depth = own_depth(path)
    if depth is None:
        raise CannotDraw("The photo has no usable depth image")
    params = studio.params
    there = with_face_boxes(asset, params.client)
    faces = picture_faces(params.heads.with_thing(there, params), getter.subjects)
    box = prepared_box("crop", getter.canvas, has_faces=bool(faces.faces))
    hardware = params.config.hardware
    still = film_still(
        path,
        box,
        studio.directory,
        film_transfer=getter.transfer,
        encoding_config=params.config,
        output_format=params.output_format,
        capabilities=detect_hardware_acceleration(hardware.backend)
        if hardware.enabled
        else HWAccelCapabilities(),
    )
    if still is None:
        raise CannotDraw("The photo could not be read")
    output = studio.directory / f"{key}_parallax.mp4"
    encode_parallax(
        Loaded(key, still, faces, params.scale_mode),
        depth,
        output,
        getter.canvas,
        seconds=asked.seconds,
        fps=getter.fps,
        seed=asked.unit.options["seed"],
        hardware=hardware.enabled,
    )
    return replace(clip, path=output, duration=asked.seconds, rotation_override=None)


def _behind(pixels: np.ndarray, canvas: tuple[int, int], picture: Loaded) -> np.ndarray:
    if picture.scale_mode == "fit":
        return np.zeros((canvas[1], canvas[0], 3), dtype=pixels.dtype)
    transfer = picture.still.plan.target_transfer
    if transfer is HdrTransfer.NONE:
        return blurred_canvas(pixels, canvas)
    space = OrdinaryRgb(transfer.value)
    return space.back(blurred_canvas(space.there(pixels), canvas))


def _crop(image: np.ndarray, area: Crop) -> np.ndarray:
    height, width = image.shape[:2]
    x = round((area.x - area.width / 2) * width)
    y = round((area.y - area.height / 2) * height)
    return image[y : y + round(area.height * height), x : x + round(area.width * width)]


def encode_parallax(
    picture: Loaded,
    depth: np.ndarray,
    output: Path,
    canvas: tuple[int, int],
    *,
    seconds: float,
    fps: int,
    seed: int,
    hardware: bool,
) -> None:
    """Frame the photo and its depth identically. Only the picture moves inside its window."""
    view = full_screen(0, picture.asset_id, picture.to_place, canvas)
    width, height = round(view.width), round(view.height)
    left, top = (canvas[0] - width) // 2, (canvas[1] - height) // 2
    still = picture.still
    pixels = cv2.resize(
        _crop(still.pixels, view.crop), (width, height), interpolation=cv2.INTER_AREA
    )
    move = Parallax(pixels, _crop(depth, view.crop), seed)
    behind = None if view.fills else _behind(pixels, canvas, picture)

    def frames() -> Iterator[np.ndarray]:
        for frame in move.frames(math.ceil(seconds * fps), hardware=hardware):
            if behind is None:
                yield frame
            else:
                whole = behind.copy()
                whole[top : top + height, left : left + width] = frame
                yield whole

    encode_rgb_frames(
        frames,
        output,
        still.plan,
        pix_fmt=still.pix_fmt,
        vf=still.vf,
        size=canvas,
        fps=fps,
        seconds=seconds,
        exact=True,
    )
