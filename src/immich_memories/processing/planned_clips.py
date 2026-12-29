"""The cut's shots as assembly will hold them, read from the plan before any media is fetched."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from immich_memories.processing.assembly_config import AssemblyClip

if TYPE_CHECKING:
    from immich_memories.generate import GenerationParams


def planned_clips(
    params: GenerationParams, rows: list[dict], directory: Path
) -> list[AssemblyClip]:
    """One clip per row of a render plan, with the date and place preparation would give it."""
    from immich_memories.analysis.facts.framing_target import picture_faces
    from immich_memories.generate_photos import memory_subjects
    from immich_memories.generate_privacy import clip_location_name

    sources = {clip.asset.id: clip.asset for clip in params.clips}
    clips = []
    for row in rows:
        # A unit of extra pictures has the date and place of the shot it stands beside, and so has
        # a shot that moved.
        asset = sources[row.get("dated_like") or row.get("near", row["asset_id"])]
        exif, still = asset.exif_info, row["render_mode"] == "still"
        clips.append(
            AssemblyClip(
                path=directory / ".remote-sources" / row["asset_id"],
                asset_id=row["asset_id"],
                duration=float(row["end"] - row["start"]),
                is_photo=still,
                date=asset.local_taken_at.isoformat()
                if still
                else asset.local_taken_at.strftime("%Y-%m-%d"),
                captured_at=asset.local_taken_at.isoformat(),
                llm_emotion=row.get("llm_emotion"),
                known_faces=picture_faces(asset, memory_subjects(params)),
                latitude=exif.latitude if exif else None,
                longitude=exif.longitude if exif else None,
                location_name=clip_location_name(exif),
                instead=tuple(planned_clips(params, row.get("members", []), directory)),
                extra="near" in row,
                outgoing_transition=row.get("join_after"),
            )
        )
    return clips
