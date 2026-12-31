"""Of the videos of one moment, the film takes the one that shows clearly more.

The selection ranks them on one frame, which can't say whether the riders ever come. A star, a
picture somebody asked for and a person the library knows keep their video.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from typing import Any

from immich_memories.analysis.clips.happening import Moment, shows_more
from immich_memories.analysis.clips.window_placing import Moments
from immich_memories.api.models import Asset

Row = dict[str, Any]
REVIEW_STAGE = "better-video"


def with_the_better_videos(
    carriers: Sequence[Row],
    *,
    assets: Mapping[str, Asset],
    moments: Moments,
    row_of: Callable[[str], Row | None],
    refuses: Callable[[Row, list[Row]], object | None],
    keep: Collection[str],
) -> tuple[list[Row], list[Row]]:
    """The cut with each such video in the place of the one chosen, and the ones left out."""

    def priority(row: Row) -> tuple[bool, str]:
        key = row["asset_id"]
        return not moments.shows_somebody_known(key), key

    film, out = list(carriers), list[Row]()
    for place, shot in enumerate(carriers):
        if not _may_give_way(shot, keep) or moments.shows_somebody_known(shot["asset_id"]):
            continue
        rest = [row for row in film if row is not shot]
        best = shot
        # A known person keeps the place even when their video was a replacement.
        # Give those videos first refusal, with a stable order for close calls.
        others_for_shot = _other_videos(shot, film, assets, row_of)
        for other in sorted(others_for_shot, key=priority):
            if _shows_more(other, best, shot["seconds"], moments) and refuses(other, rest) is None:
                best = other
        if best is not shot:
            moment = [shot["asset_id"], *shot["moment_alternatives"]]
            others = [asset_id for asset_id in moment if asset_id != best["asset_id"]]
            film[place] = best | {"moment_alternatives": others}
            why = "another video of this moment shows more"
            out.append(shot | {"reason": why, "review_stage": REVIEW_STAGE})
    return film, out


def _shows_more(other: Row, than: Row, hold: float, moments: Moments) -> bool:
    def shown(row: Row) -> Sequence[Moment]:
        return moments(row["asset_id"], float(row["raw_seconds"]) / 2)

    known = moments.shows_somebody_known(other["asset_id"])
    incumbent_known = moments.shows_somebody_known(than["asset_id"])
    if incumbent_known and not known:
        return False
    current, candidate = shown(than), shown(other)
    if not shows_more(candidate, current, hold=hold, known=known, current_known=incumbent_known):
        return False

    def speaker(row: Row, seen: Sequence[Moment]) -> bool:
        # Only speech that coincides with a face distinguishes a conversation from
        # a loudspeaker. If both have it, the pictures still decide.
        faces = [m.second for m in seen if m.face > 0]
        if not faces:
            return False
        speech = row.get("speech_regions")
        if speech is None:
            speech = moments.speech(row["asset_id"], hold)
        return any(start <= t < end for start, end in speech for t in faces)

    return not speaker(than, current) or speaker(other, candidate)


def _may_give_way(shot: Row, keep: Collection[str]) -> bool:
    return (
        shot["kind"] == "video"
        and "start_time" not in shot
        and not shot.get("favourite")
        and shot["asset_id"] not in keep
    )


def _other_videos(
    shot: Row, film: list[Row], assets: Mapping[str, Asset], row_of: Callable[[str], Row | None]
) -> list[Row]:
    shown = {row["asset_id"] for row in film}
    rows = (
        row_of(asset_id)
        for asset_id in shot.get("moment_alternatives") or ()
        if asset_id in assets and asset_id not in shown
    )
    return [row for row in rows if row is not None and row["kind"] == "video"]
