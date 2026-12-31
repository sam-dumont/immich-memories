"""Which music styles a film may have: the very energetic ones need the film to earn them.

Drum and bass, post-rock and funk are the loudest styles in the pool. Played over a quiet month
or a family dinner they are the wrong film, so each is a property of the style (and the mood row it
sits in): it plays only for a film whose own facts call for it (`film_mood.style_gate_for`). The gate holds wherever a style
is chosen: in every mood's table, for generated music and for the bundled library.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# Style -> what the film must be. "action": an energetic film, most of it in motion (sports,
# a ski day). "party": an energetic film full of people (a party, a gathering).
GATED_STYLES: dict[str, str] = {"dnb": "action", "postrock": "action", "funk": "party"}
# Post-rock is only loud in the energetic rows; under a nostalgic film it is slow and free.
FREE_UNDER: dict[str, frozenset[str]] = {"postrock": frozenset({"nostalgic"})}


# Other names a library tag may use for a gated style.
_ALIASES = {
    "post-rock": "postrock",
    "post rock": "postrock",
    "drum and bass": "dnb",
    "drum-and-bass": "dnb",
    "drumandbass": "dnb",
}


def canonical_style(name: str) -> str:
    """A style's key as the generator knows it ("Post-Rock" -> "postrock")."""
    lowered = name.strip().lower()
    return _ALIASES.get(lowered, lowered)


def spoken(name: str) -> str:
    """A genre's name as it is compared: "Hip-Hop" and "hip_hop" are both "hip hop"."""
    return re.sub(r"[-_\s]+", " ", name.lower()).strip()


@dataclass(frozen=True)
class StyleGate:
    """What a film earns. The default earns nothing, so a caller without facts gets the calm pool."""

    action: bool = False
    party: bool = False
    # Genres this owner never wants (`audio.refused_genres`).
    refused: tuple[str, ...] = ()

    def refuses(self, *names: str) -> bool:
        """Whether one of these names holds a refused genre, as whole words."""
        said = [spoken(name) for name in names]
        return any(
            re.search(rf"\b{re.escape(word)}\b", name)
            for word in map(spoken, self.refused)
            if word
            for name in said
        )

    def allows(self, style: str, mood: str | None = None) -> bool:
        """Whether this film may have the style in this mood's row.

        Ungated styles are always allowed, and so is a gated one in a row it is free under
        (`FREE_UNDER`: post-rock for a nostalgic film).
        """
        if self.refuses(style) or style in map(canonical_style, self.refused):
            return False
        need = GATED_STYLES.get(style)
        if need is None or mood in FREE_UNDER.get(style, ()):
            return True
        return self.action if need == "action" else self.party
