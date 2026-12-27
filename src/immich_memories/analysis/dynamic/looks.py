"""What a shot shows, as far as a join to the next one cares.

Read from the preview the run already has, the faces Immich found and the picture's caption.
Nothing is fetched but the faces, and no model is asked.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from immich_memories.analysis.preparation.pixels import pixel_facts
from immich_memories.processing.join_geometry import Box

__all__ = ["ShotLook", "look_of"]

# Darker than this, a fast move shows nothing.
_LIT = 85.0
# Less sharp than this, a picture gives nothing to look at while it opens.
_SHARP = 60.0
_LIVELY = re.compile(
    r"\b(laugh\w*|run\w*|jump\w*|swing\w*|splash\w*|danc\w*|crawl\w*|climb\w*|play\w*|smil\w*"
    r"|pool|walk\w*|snow)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class ShotLook:
    """`aspect` is width over height. `faces` is None when nobody can say whether there are any."""

    aspect: float
    faces: tuple[Box, ...] | None = None
    sharpness: float = 0.0
    brightness: float = 255.0
    lively: bool = False

    @property
    def lit(self) -> bool:
        return self.brightness > _LIT

    @property
    def sharp(self) -> bool:
        return self.sharpness > _SHARP


def look_of(preview: bytes, faces: tuple[Box, ...] | None, caption: str) -> ShotLook | None:
    """What the preview and its caption say, or None when the preview can't be read."""
    try:
        facts = pixel_facts(preview)
    except (OSError, ValueError):
        return None
    return ShotLook(
        float(str(facts["width"])) / float(str(facts["height"])),
        faces,
        float(str(facts["sharpness"])),
        float(str(facts["brightness"])),
        _LIVELY.search(caption) is not None,
    )
