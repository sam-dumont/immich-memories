"""Photo rendering, budget allocation, and clip merging for generate pipeline."""

from __future__ import annotations

import logging
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from immich_memories.processing.assembly_config import (
    AssemblyClip,
)

if TYPE_CHECKING:
    from immich_memories.api.models import Asset, VideoClipInfo
    from immich_memories.generate import GenerationParams

logger = logging.getLogger(__name__)


def detect_photo_resolution(params: GenerationParams) -> tuple[int, int]:
    """Return the same memoized canvas used by final assembly."""
    from immich_memories.processing.output_canvas import resolve_generation_canvas

    canvas = resolve_generation_canvas(params)
    return canvas.width, canvas.height


def memory_subjects(params: GenerationParams) -> tuple[str, ...]:
    """The people the film is about, by name; empty for a film about nobody in particular."""
    named = (*params.memory_people, params.person_name)
    # memory_people arrive casefolded and person_name as typed: one person, not two.
    return tuple(dict.fromkeys(" ".join(name.split()).casefold() for name in named if name))


def with_face_boxes(asset: Asset, client: Any) -> Asset:
    """The asset with Immich's face boxes on it, for the move to frame.

    Immich's asset and search endpoints name the people in a picture but carry
    no geometry for them; the boxes come from their own endpoint, one request
    per still. A failed read leaves the still without faces: it moves toward
    its centre rather than failing the film. That covers every way the read can
    fail: Immich's refusal, a dropped connection, a reply this code cannot parse,
    and a household client reporting that the owning account could not read it.
    """
    import httpx

    from immich_memories.api.access_clients import AccountReadFailed
    from immich_memories.api.immich import ImmichAPIError

    if client is None or asset.faces or any(person.faces for person in asset.people):
        return asset
    try:
        faces = list(client.get_asset_faces(asset.id))
    except (ImmichAPIError, AccountReadFailed, httpx.HTTPError, OSError, ValueError) as exc:
        logger.debug("No face boxes for %s: %s", asset.id, type(exc).__name__)
        return asset
    return asset.model_copy(update={"faces": faces}) if faces else asset


def render_photo_as_clip(
    clip: VideoClipInfo,
    params: GenerationParams,
    output_dir: Path,
    *,
    source_path: Path | None = None,
    duration_seconds: float | None = None,
) -> AssemblyClip | None:
    """Download and render a photo as an animated video clip for assembly.

    Uses the same rendering pipeline as photo_pipeline.render_single_photo:
    downloads from Immich, prepares the source (HEIC decode, gain map),
    then streams Ken Burns frames to FFmpeg.
    """
    from immich_memories.config.models.render import normalize_scale_mode
    from immich_memories.photos.photo_pipeline import render_single_photo
    from immich_memories.processing.ffmpeg_prober import FILM_WITHOUT_VIDEO_FPS
    from immich_memories.processing.hardware import (
        HWAccelCapabilities,
        detect_hardware_acceleration,
    )

    if not params.client and source_path is None:
        logger.warning("No Immich client — cannot render photo clip")
        return None

    photo_dir = output_dir / "photos"
    photo_dir.mkdir(exist_ok=True)

    target_w, target_h = detect_photo_resolution(params)
    photo_config = params.config.photos
    if duration_seconds is not None:
        photo_config = photo_config.model_copy(update={"duration": duration_seconds})
    held = photo_config.duration
    layout = params.shot_layout
    slot = None if layout is None else layout.slot_of(clip.asset.id)
    cell = None if layout is None else layout.cell_of(clip.asset.id)
    if layout is not None and slot is not None and cell is not None:
        # A still that shares a slot (#2468) is cropped around its faces to fill its
        # cell and makes a single photo's move, planned for the cell, over the whole
        # slot: every still of the slot starts, runs and eases together. It still
        # counts its own time, which the slot is the longest of.
        from immich_memories.processing.slot_timing import slot_extensions

        join = 0.5 if params.transition_duration is None else params.transition_duration
        extension = slot_extensions(layout.slots, join)[slot]
        target_w, target_h = cell.width, cell.height
        look = "crop"
        photo_config = photo_config.model_copy(
            update={"duration": max(held, slot.seconds) + extension}
        )
    else:
        slot = None
        look = normalize_scale_mode(params.scale_mode or params.config.defaults.scale_mode)

    result = render_single_photo(
        asset=with_face_boxes(clip.asset, params.client),
        config=photo_config,
        target_w=target_w,
        target_h=target_h,
        work_dir=photo_dir,
        download_fn=params.client.download_asset if params.client else None,
        fps=params.photo_fps or FILM_WITHOUT_VIDEO_FPS,
        source_path=source_path,
        encoding_config=params.config,
        output_format=params.output_format,
        capabilities=(
            detect_hardware_acceleration(params.config.hardware.backend)
            if params.config.hardware.enabled
            else HWAccelCapabilities()
        ),
        scale_mode=look,
        subjects=memory_subjects(params),
        film_transfer=params.photo_transfer,
        fills_cell=slot is not None,
    )
    if result is None:
        logger.warning(f"Failed to render photo {clip.asset.id}")
        return None
    return result if slot is None else replace(result, duration=held)


def render_video_frame_as_clip(
    clip: VideoClipInfo,
    params: GenerationParams,
    output_dir: Path,
    *,
    video_path: Path,
    frame_seconds: float,
) -> AssemblyClip | None:
    """Sample one chosen video frame and render it through the photo pipeline."""
    from immich_memories.processing.frame_sampling import extract_frame_at
    from immich_memories.processing.hdr_utilities import still_sdr_filter

    photo_dir = output_dir / "photos"
    photo_dir.mkdir(exist_ok=True)
    target_w, _target_h = detect_photo_resolution(params)
    frame_path = extract_frame_at(
        video_path,
        timestamp=frame_seconds,
        width=clip.width or target_w,
        output_path=photo_dir / f"{clip.asset.id}_editorial-frame.jpg",
        video_filter=still_sdr_filter(video_path),
    )
    if frame_path is None:
        logger.warning("Failed to sample editorial still for %s", clip.asset.id)
        return None
    segment = params.clip_segments.get(clip.asset.id)
    duration_seconds = None if segment is None else segment[1] - segment[0]
    return render_photo_as_clip(
        clip,
        params,
        output_dir,
        source_path=frame_path,
        duration_seconds=duration_seconds,
    )
