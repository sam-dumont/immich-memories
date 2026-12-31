"""What a shot shows, as far as a join to the next one cares.

Read from the preview the run already has, the faces Immich found and what the small classifiers read
of what goes on in it. Nothing is fetched but the faces, and no model is asked.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from immich_memories.analysis.preparation.pixels import pixel_facts
from immich_memories.processing.join_geometry import Box
from immich_memories.triage.activity import is_lively

__all__ = ["ShotLook", "look_of"]


@dataclass(frozen=True, slots=True)
class ShotLook:
    """`aspect` is width over height. `faces` is None when nobody can say whether there are any."""

    aspect: float
    faces: tuple[Box, ...] | None = None
    lively: bool = False


def look_of(
    preview: bytes, faces: tuple[Box, ...] | None, heads: Iterable[tuple[str, str]]
) -> ShotLook | None:
    """What the preview and the picture's labels say, or None when the preview can't be read."""
    try:
        facts = pixel_facts(preview)
    except (OSError, ValueError):
        return None
    return ShotLook(
        float(str(facts["width"])) / float(str(facts["height"])),
        faces,
        is_lively(heads),
    )
