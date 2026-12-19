"""The run's shared slots (#2468), decided once from the cut before any source is prepared.

Preparation reads the layout to render a still straight into its cell and for its
slot's time; assembly reads it to put each slot's cells on one canvas. A render
worker is handed the same slots in its plan rather than deciding them again.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

from immich_memories.processing.join_policy import ShotFacts, parse_taken_at
from immich_memories.processing.shot_layout import (
    LayoutShot,
    SharedSlot,
    ShotLayout,
    plan_shot_layout,
)

if TYPE_CHECKING:
    from immich_memories.analysis.runtime.plan import EditorialSelection
    from immich_memories.api.models import VideoClipInfo
    from immich_memories.generate import GenerationParams


def _displayed_size(params: GenerationParams, clip: VideoClipInfo) -> tuple[int, int]:
    width, height = clip.width or clip.asset.width, clip.height or clip.asset.height
    override = params.clip_rotations.get(clip.asset.id)
    turn = clip.rotation if override is None else override
    return (height, width) if turn in (90, 270) else (width, height)


def _on_screen(
    params: GenerationParams, clip: VideoClipInfo, directive: EditorialSelection | None
) -> tuple[float, bool]:
    """How long preparation makes the shot, and whether it moves."""
    from immich_memories.generate_clips import photo_hold_seconds, segment_window
    from immich_memories.generate_downloads import preparation_route

    route = preparation_route(clip, directive, params.config)
    if route == "photo":
        hold = photo_hold_seconds(params, clip, directive)
        return (params.config.photos.duration if hold is None else hold), False
    start, end = segment_window(params, clip)
    if clip.editorial_live_manifest is not None:
        start, end = clip.editorial_live_manifest["selected_interval"]
    return end - start, route != "still"


def _face_boxes(
    params: GenerationParams, clip: VideoClipInfo, canvas: tuple[int, int] | None
) -> tuple[tuple[float, float, float, float], ...]:
    """A shot's faces as shares of its frame, read only where a slot would crop it.

    The layout keeps a shot out of a slot whose crop would cut one of its faces.
    """
    from immich_memories.generate_photos import with_face_boxes

    width, height = _displayed_size(params, clip)
    if canvas is None or width <= 0 or height <= 0 or (width > height) == (canvas[0] > canvas[1]):
        return ()
    asset = with_face_boxes(clip.asset, params.client)
    faces = [*asset.faces, *(face for person in asset.people for face in person.faces)]
    return tuple(
        (
            face.bounding_box_x1 / face.image_width,
            face.bounding_box_y1 / face.image_height,
            face.bounding_box_x2 / face.image_width,
            face.bounding_box_y2 / face.image_height,
        )
        for face in faces
        if face.image_width > 0 and face.image_height > 0
    )


def _shot(
    params: GenerationParams,
    clip: VideoClipInfo,
    directive: EditorialSelection | None,
    canvas: tuple[int, int] | None = None,
) -> LayoutShot:
    seconds, moving = _on_screen(params, clip, directive)
    exif = clip.asset.exif_info
    place = None
    if exif is not None and exif.latitude is not None and exif.longitude is not None:
        place = (float(exif.latitude), float(exif.longitude))
    width, height = _displayed_size(params, clip)
    taken_at = parse_taken_at(clip.asset.local_taken_at.isoformat())
    people = frozenset(person.id for person in clip.asset.people if person.id)
    return LayoutShot(
        clip.asset.id,
        width,
        height,
        seconds,
        moving,
        ShotFacts(taken_at=taken_at, place=place),
        people,
        _face_boxes(params, clip, canvas),
        frozenset(directive.repeats) if directive is not None else frozenset(),
    )


def shot_layout(
    params: GenerationParams, groups: Sequence[Sequence[str]] | None = None
) -> ShotLayout:
    """The film's shared slots on its canvas, or the ``groups`` a render plan carries."""
    from immich_memories.config.models.render import normalize_scale_mode
    from immich_memories.processing.output_canvas import resolve_generation_canvas

    canvas = resolve_generation_canvas(params)
    size = (canvas.width, canvas.height)
    directives = {selection.asset_id: selection for selection in params.editorial_selections}
    if groups is None:
        look = normalize_scale_mode(params.scale_mode or params.config.defaults.scale_mode)
        shots = [
            _shot(params, clip, directives.get(clip.asset.id), size if look != "fit" else None)
            for clip in params.clips
        ]
        return plan_shot_layout(shots, size, look)
    shots = [_shot(params, clip, directives.get(clip.asset.id)) for clip in params.clips]
    seconds = {shot.asset_id: shot.seconds for shot in shots}
    return ShotLayout(
        size,
        tuple(
            SharedSlot(tuple(group), max(seconds[asset_id] for asset_id in group))
            for group in groups
        ),
    )
