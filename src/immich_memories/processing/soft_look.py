"""How a film with its effects on joins its shots: cards over its own pictures, no two faces mixed.

`fade_color: blur` gives the cards their look. The rest of it is here: a fade between two shots
that both show a face would lay one face over the other, so it plays as a straight cut in the
middle of the time the fade had. The film's length, its sound and its beats stay the same.
Two or three pictures that share the screen come on with their join, in place from the first
frame.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from immich_memories.processing.join_policy import FADE, LONG_FADE

if TYPE_CHECKING:
    from immich_memories.processing.assembly_config import AssemblyClip

__all__ = ["BLUR", "SoftLook"]

# The `fade_color` that is no colour: cards, titles and dips go through the pictures' own blur.
BLUR = "blur"


@dataclass(frozen=True, slots=True)
class SoftLook:
    """What a render knows of its shots' faces. A shot that isn't in `faceless` may show one."""

    faceless: frozenset[str] = field(default_factory=frozenset)

    def may_show_a_face(self, clip: AssemblyClip) -> bool:
        if clip.is_title_screen:
            return False
        return any(shot.asset_id not in self.faceless for shot in (clip.cells or (clip,)))

    def straight_fades(
        self, clips: Sequence[AssemblyClip], transitions: Sequence[str]
    ) -> frozenset[int]:
        """The fades that play as a straight cut, by the index of the clip before them."""
        faces = [self.may_show_a_face(clip) for clip in clips]
        return frozenset(
            index
            for index, kind in enumerate(transitions)
            if kind in {FADE, LONG_FADE} and faces[index] and faces[index + 1]
        )
