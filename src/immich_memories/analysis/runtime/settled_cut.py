"""The projected cut as the dynamic step reads it: at the lengths the render will play."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from immich_memories.analysis.dynamic.cut import (
    CutShot,
    SettledCut,
    join_overlaps,
    longest_photo,
    read_only,
)
from immich_memories.analysis.structure.group_material import GroupMaterial
from immich_memories.processing.join_policy import ShotFacts, parse_taken_at
from immich_memories.tracking.timing import active

if TYPE_CHECKING:
    from immich_memories.analysis.dynamic.units import DynamicPlan
    from immich_memories.analysis.runtime.source_route import EditorialSourcePlan
    from immich_memories.api.models import Asset


def settled_cut(
    carriers: Sequence[Mapping[str, Any]],
    projected: EditorialSourcePlan,
    photo_seconds: float,
    found: Mapping[str, Any] | None = None,
) -> SettledCut:
    """The cut selection settled, with everything it wrote about each shot and what it `found`
    for groups, when it was asked to look."""
    if projected.render_timing is None:
        raise ValueError("The cut has no settled lengths")
    policy = projected.render_timing["policy"]
    assets = {row.clip.asset.id: row.clip.asset for row in projected.candidates}
    shots = projected.plan.selections
    overlaps = join_overlaps(
        [_facts(assets[shot.asset_id]) for shot in shots],
        policy["transition"],
        policy["transition_duration"],
    )
    return SettledCut(
        tuple(
            CutShot(
                shot.asset_id,
                (shot.end_time or 0.0) - (shot.start_time or 0.0),
                moving=shot.render_mode == "motion",
                favourite=bool(row.get("favourite")),
                slot=shot.slot if shot.slot and len(shot.slot) > 1 else (),
                overlap_after=overlap,
                facts=read_only(row),
            )
            for row, shot, overlap in zip(carriers, shots, overlaps, strict=True)
        ),
        longest_photo(photo_seconds),
        material=GroupMaterial() if found is None else GroupMaterial.from_record(found),
    )


def count_extra_pictures(found: Mapping[str, Any] | None, plan: DynamicPlan | None) -> None:
    """How many extra pictures there were, were used and stayed out, for the run's report."""
    collected = active()
    if collected is None or found is None:
        return
    collected.diagnostics["extra_pictures"] = {
        "usable": len(found["extras"]),
        "used": sum(len(unit.extra) for unit in plan.units) if plan is not None else 0,
        "refused": {reason: len(ids) for reason, ids in found["refused"].items()},
        "not_looked_at": len(found["not_looked_at"]),
    }


def _facts(asset: Asset) -> ShotFacts:
    exif = asset.exif_info
    place = None
    if exif is not None and exif.latitude is not None and exif.longitude is not None:
        place = (exif.latitude, exif.longitude)
    return ShotFacts(taken_at=parse_taken_at(asset.local_taken_at), place=place)
