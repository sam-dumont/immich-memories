"""The run's shared slots (#2468), as selection decided them, laid on the film's canvas.

Selection decides the slots with the cut and records each shot's on its editorial
selection (`EditorialSelection.slot`); the render shows them as given, so the time
selection counted for them is the time they take. Only a cut made before selection
decided slots, or changed by hand since, has them decided here, before any source is
prepared. Preparation reads the layout to render a still straight into its cell and for
its slot's time; assembly reads it to put each slot's cells on one canvas. A render
worker is handed the same slots in its plan rather than deciding them again.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import replace
from typing import TYPE_CHECKING

from immich_memories.analysis.facts.framing_target import film_presence, picture_faces
from immich_memories.processing.join_policy import ShotFacts, parse_taken_at
from immich_memories.processing.screen_fill import FilmLook, ScreenShot
from immich_memories.processing.shot_faces import face_shares, with_face_boxes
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

logger = logging.getLogger(__name__)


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
    width, height = _displayed_size(params, clip)
    if canvas is None or width <= 0 or height <= 0 or (width > height) == (canvas[0] > canvas[1]):
        return ()
    return face_shares(with_face_boxes(clip.asset, params.client))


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


def film_look(params: GenerationParams) -> FilmLook:
    """How this render shows a picture of another shape, and whose faces its crops keep."""
    from immich_memories.config.models.render import normalize_scale_mode
    from immich_memories.generate_photos import memory_subjects

    mode = normalize_scale_mode(params.scale_mode or params.config.defaults.scale_mode)
    return FilmLook(mode, memory_subjects(params))


def voting_shots(params: GenerationParams, look: FilmLook) -> list[ScreenShot]:
    """The shots an automatic orientation is read from: the cut without its shared slots'
    partners, each for the seconds it plays."""
    from immich_memories.processing.output_canvas import voting_clips

    directives = {selection.asset_id: selection for selection in params.editorial_selections}
    presence = film_presence(clip.asset for clip in params.clips)
    shots = []
    for clip in voting_clips(params.clips, params.editorial_selections):
        seconds, moving = _on_screen(params, clip, directives.get(clip.asset.id))
        shot = ScreenShot(
            *_displayed_size(params, clip), seconds, still=not moving, asset_id=clip.asset.id
        )
        if shot.still and look.crops:
            asset = with_face_boxes(clip.asset, params.client)
            shot = replace(shot, faces=picture_faces(asset, look.subjects, presence))
        shots.append(shot)
    return shots


def _decided_slots(params: GenerationParams) -> list[tuple[str, ...]] | None:
    """The slots selection decided for this cut, or None when it decided none for it."""
    directives = {selection.asset_id: selection for selection in params.editorial_selections}
    slots = [getattr(directives.get(clip.asset.id), "slot", None) for clip in params.clips]
    if not slots or any(slot is None for slot in slots):
        return None
    return [slot for slot in dict.fromkeys(slots) if slot is not None and len(slot) > 1]


def _shown_together(
    group: Sequence[str], order: Sequence[str], shapes: dict[str, tuple[int, int]], canvas
) -> bool:
    """Whether the render can show ``group`` as one slot: every shot still in the cut, in
    a row, and each of the canvas's other shape. A shot gone, moved or turned since
    selection leaves its partners alone."""
    if len(group) < 2 or not set(group) <= set(order):
        return False
    start = order.index(group[0])
    if tuple(order[start : start + len(group)]) != tuple(group):
        return False
    landscape = canvas[0] > canvas[1]
    return all(
        (width < height) if landscape else (width > height)
        for width, height in (shapes[asset_id] for asset_id in group)
    )


def shot_layout(
    params: GenerationParams, groups: Sequence[Sequence[str]] | None = None
) -> ShotLayout:
    """The film's shared slots on its canvas: the ``groups`` a render plan carries, else
    the ones selection decided, else decided here for a cut that has none."""
    from immich_memories.generate_canvas import resolve_generation_canvas

    canvas = resolve_generation_canvas(params)
    size = (canvas.width, canvas.height)
    directives = {selection.asset_id: selection for selection in params.editorial_selections}
    look = film_look(params).mode
    if groups is None:
        groups = _decided_slots(params)
    if groups is None:
        shots = [
            _shot(params, clip, directives.get(clip.asset.id), size if look != "fit" else None)
            for clip in params.clips
        ]
        return plan_shot_layout(shots, size, look)
    shots = [_shot(params, clip, directives.get(clip.asset.id)) for clip in params.clips]
    seconds = {shot.asset_id: shot.seconds for shot in shots}
    order = [shot.asset_id for shot in shots]
    shapes = {shot.asset_id: (shot.width, shot.height) for shot in shots}
    kept = [tuple(group) for group in groups if _shown_together(group, order, shapes, size)]
    if len(kept) < len(groups):
        logger.info(
            "%d shared slots no longer fit the cut; their shots play alone", len(groups) - len(kept)
        )
    moving = {shot.asset_id for shot in shots if shot.moving}
    return ShotLayout(
        size,
        tuple(
            SharedSlot.of((asset_id, seconds[asset_id], asset_id in moving) for asset_id in group)
            for group in kept
        ),
    )
