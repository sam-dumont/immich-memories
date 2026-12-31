"""What a picture has in common with the film's shots, so that a group of them has a subject.

That is the story selection put it in: the trip, the party, the afternoon a shot was chosen for. A
picture of a story the film doesn't tell has no place beside one, however much it looks like it. A
film about one event has that for a subject, all of it.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from immich_memories.api.models import Asset

__all__ = ["picture_ties"]


def picture_ties(
    shots: Sequence[Asset],
    others: Iterable[Asset],
    story_of: Mapping[str, str],
    *,
    one_event: bool = False,
) -> dict[str, tuple[str, ...]]:
    """By picture, the story it shares with these shots of a film. One that shares none isn't
    there."""
    if one_event:
        return {asset.id: ("event",) for asset in (*shots, *others)}
    told = {story_of[shot.id] for shot in shots if shot.id in story_of}
    return {
        asset.id: (f"story {story}",)
        for asset in (*shots, *others)
        if (story := story_of.get(asset.id)) in told
    }
