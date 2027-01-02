"""The projected cut as the dynamic step reads it: at the lengths the render will play."""

from __future__ import annotations

import json
import tempfile
from collections.abc import Callable, Mapping, Sequence
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Any

from immich_memories.analysis.clips.budget import still_floor
from immich_memories.analysis.clips.peak_action import Action
from immich_memories.analysis.clips.shot_actions import ShotActions, ShotPart
from immich_memories.analysis.dynamic.cut import (
    CutShot,
    SettledCut,
    join_overlaps,
    longest_photo,
    read_only,
)
from immich_memories.analysis.dynamic.rules import wall_clock
from immich_memories.analysis.dynamic.walk_finder import MovingVideo
from immich_memories.analysis.dynamic.walkers import who_walks
from immich_memories.analysis.film.straight_cuts import shot_facts
from immich_memories.analysis.places.names import shown_city
from immich_memories.analysis.structure.group_material import plays_without_speech
from immich_memories.processing.assembly_config import AssemblyClip, TitleScreenSettings
from immich_memories.processing.editorial_timing import read_editorial_timeline
from immich_memories.processing.timeline_preview import cards_before

if TYPE_CHECKING:
    from immich_memories.analysis.clips.walk_readings import WalkReadings
    from immich_memories.analysis.dynamic.looks import ShotLook
    from immich_memories.analysis.dynamic.opening_finder import OpenedPhoto
    from immich_memories.analysis.runtime.plan import EditorialSelection
    from immich_memories.analysis.runtime.source_route import EditorialSourcePlan
    from immich_memories.api.models import Asset


def _has_depth(asset: Asset, download: Callable[[str, Path], Path] | None) -> bool:
    from immich_memories.photos.parallax import may_have_depth

    if download is None or not may_have_depth(asset):
        return False
    from immich_memories.photos.depth import own_depth

    try:
        # Immich previews have no auxiliary images. Keep only the answer in the cut.
        with tempfile.TemporaryDirectory() as folder:
            return own_depth(download(asset.id, Path(folder) / "photo.heic")) is not None
    except Exception:  # WHY: losing a depth read costs only this move.
        return False


def settled_cut(
    carriers: Sequence[Mapping[str, Any]],
    projected: EditorialSourcePlan,
    photo_seconds: float,
    look_of: Callable[[Asset], ShotLook | None] = lambda _asset: None,
    described: Callable[[Asset], str] = lambda _asset: "",
    walks: WalkReadings | None = None,
    action_of: Callable[[ShotPart], Action | None] = lambda _part: None,
    photo_of: Callable[[Asset], OpenedPhoto | None] = lambda _asset: None,
    download_original: Callable[[str, Path], Path] | None = None,
) -> SettledCut:
    """The cut selection settled, with everything it wrote about each shot."""
    if projected.render_timing is None:
        raise ValueError("The cut has no settled lengths")
    policy = projected.render_timing["policy"]
    assets = {row.clip.asset.id: row.clip.asset for row in projected.candidates}
    shots = projected.plan.selections
    overlaps = join_overlaps(
        [shot_facts(assets[shot.asset_id]) for shot in shots],
        policy["transition"],
        policy["transition_duration"],
    )
    played = {shot.asset_id: (row, shot) for row, shot in zip(carriers, shots, strict=True)}

    def action(asset_id: str) -> tuple[ShotPart, Action] | None:
        part = _part_of(*played[asset_id], assets)
        found = None if part is None else action_of(part)
        return None if part is None or found is None else (part, found)

    cards = _cards([assets[shot.asset_id] for shot in shots if _opens_screen(shot)], projected)
    timeline = read_editorial_timeline(projected.render_timing)
    return SettledCut(
        tuple(
            CutShot(
                shot.asset_id,
                (shot.end_time or 0.0) - (shot.start_time or 0.0),
                moving=shot.render_mode == "motion",
                can_stand=plays_without_speech(row),
                favourite=bool(row.get("favourite")),
                slot=shot.slot if shot.slot and len(shot.slot) > 1 else (),
                overlap_after=overlap,
                taken_at=wall_clock(assets[shot.asset_id].local_taken_at),
                place=shot_facts(assets[shot.asset_id]).place,
                card=cards.get(shot.asset_id),
                facts=read_only(row),
            )
            for row, shot, overlap in zip(carriers, shots, overlaps, strict=True)
        ),
        longest_photo(photo_seconds),
        still_floor(photo_seconds),
        overlap_of_one_more=policy["transition_duration"]
        if policy["transition"] == "crossfade"
        else 0.0,
        smart_fade=policy["transition_duration"] if policy["transition"] == "smart" else None,
        look=cache(lambda asset_id: look_of(assets[asset_id])),
        has_depth=cache(lambda asset_id: _has_depth(assets[asset_id], download_original)),
        video=cache(
            lambda asset_id: _video(
                assets[asset_id], *played[asset_id], described, tuple(assets.values())
            )
        ),
        walks=walks,
        allowed_seconds=timeline.shots_on_screen,
        target_seconds=timeline.target_duration,
        title_seconds=timeline.title_duration,
        divider_seconds=timeline.divider_duration,
        ending_seconds=timeline.ending_duration,
        action=cache(action),
        camera_shifts=action_of.camera_shifts if isinstance(action_of, ShotActions) else None,
        photo=lambda asset_id: (
            None if played[asset_id][1].render_mode == "motion" else photo_of(assets[asset_id])
        ),
    )


def _video(
    asset: Asset,
    row: Mapping[str, Any],
    shot: EditorialSelection,
    described: Callable[[Asset], str],
    library: Sequence[Asset] = (),
) -> MovingVideo | None:
    """The video a shot plays; `library` are the film's pictures, for who was there. A Live Photo's clip isn't one: it is stitched and has no more."""
    if shot.render_mode != "motion" or row.get("live_material") or not asset.duration_seconds:
        return None
    if shot.start_time is None or shot.end_time is None:
        return None
    return MovingVideo(
        asset,
        (shot.start_time, shot.end_time),
        asset.duration_seconds,
        tuple((float(start), float(end)) for start, end in row.get("speech_regions") or ()),
        who_walks(asset, described(asset), library),
    )


def _part_of(
    row: Mapping[str, Any], shot: EditorialSelection, assets: Mapping[str, Asset]
) -> ShotPart | None:
    """What a video shows of its clip; None for a Live Photo, which has several clips."""
    if shot.render_mode != "motion" or row.get("live_material") or shot.end_time is None:
        return None
    return ShotPart(assets[shot.asset_id], shot.start_time or 0.0, shot.end_time)


def _opens_screen(shot: EditorialSelection) -> bool:
    """A shared screen is one clip to the card planner, under its first shot."""
    return not shot.slot or shot.slot[0] == shot.asset_id


def _cards(assets: Sequence[Asset], projected: EditorialSourcePlan) -> dict[str, str]:
    """The month, year and place cards the film will show, by the shot each comes right before.

    Read from the timing the cut was bound to; the render, which knows home and the maps too,
    checks them again.
    """
    assert projected.render_timing is not None  # noqa: S101
    policy = projected.render_timing["policy"]
    options = json.loads(policy["title_settings_json"])
    if options is None:
        return {}
    timeline = read_editorial_timeline(projected.render_timing)
    months = timeline.divider_month_keys
    titles = TitleScreenSettings(
        **options,
        memory_type=policy["memory_type"],
        max_dividers=timeline.max_dividers,
        included_month_dividers=None if months is None else frozenset(months),
    )
    return cards_before([_clip(asset) for asset in assets], titles)


def _clip(asset: Asset) -> AssemblyClip:
    exif = asset.exif_info
    return AssemblyClip(
        Path(),
        1.0,
        asset_id=asset.id,
        date=asset.local_taken_at.isoformat(),
        latitude=exif.latitude if exif else None,
        longitude=exif.longitude if exif else None,
        location_name=(exif.place_name or shown_city(exif)) if exif else None,
    )
