"""Which pictures of a finished pass can't be read because of what they are.

A 404 on a picture's own media or a file that does not decode is about that picture: every
other picture of its month is as ready as it will be. A timeout, a 5xx, a refused key or a
model service that failed says nothing about the picture, so it stays unfinished work.
"""

from __future__ import annotations

from collections.abc import Sequence

from immich_memories.analysis.preparation.acquire import PreparationResult
from immich_memories.analysis.preparation.detector_frames import STAGE as DETECTOR_FRAMES
from immich_memories.analysis.preparation.model_facts import CLIP_COMPANION
from immich_memories.api.models import Asset

# Failures that leave a picture owing a fact while saying nothing about the picture itself.
# The optional readings (motion, obstruction, clip frames) are not here: nothing owes them.
_UNFINISHED = frozenset({"preview", "pixel", "caption", "faces", DETECTOR_FRAMES})


def left_out_sources(result: PreparationResult) -> dict[str, str]:
    """The pictures no cut and no reading can use, each with its reason."""
    return {**result.unservable_sources, **result.dropped_sources}


def unreadable_pictures(result: PreparationResult, assets: Sequence[Asset]) -> set[str]:
    """The pictures whose own media, or whose Live Photo clip, is all that kept them unread."""
    named = [key.partition(":") for key in result.failures]
    unfinished = {
        asset_id
        for kind, _, asset_id in named
        if kind in _UNFINISHED
        and not (kind == DETECTOR_FRAMES and asset_id in result.unreadable_clips)
    }
    refused = {asset_id for kind, _, asset_id in named if kind == CLIP_COMPANION}
    refused |= left_out_sources(result).keys()
    media = {asset.id: {asset.id, asset.live_photo_video_id or asset.id} for asset in assets}
    return {asset_id for asset_id, ids in media.items() if ids & refused and not ids & unfinished}
