"""What the app can find and draw, but no film uses yet: it proposes too many wrong ones on a
library it doesn't know. The code and its tests stay; a name leaves the list when it is good."""

from __future__ import annotations

from immich_memories.analysis.structure.group_material import THEMES
from immich_memories.processing.drawn_joins import CARRY_ON, OPENING

__all__ = ["NOT_READY", "is_ready"]

NOT_READY = frozenset({THEMES, CARRY_ON, OPENING})


def is_ready(part: str) -> bool:
    return part not in NOT_READY
