"""What a Flash service can be asked for, as its `/health` says it.

The service plays what it is given and knows nothing about films. It offers Flash's own steps: a
plain take, a run that only writes the score, and a take from a given score at a given tempo. What
a film wants of its song is worked out in the app (`flash_shape`), so a new kind of film needs no
new service.

The two are updated apart. The service lists what it `can` do, and the app asks for nothing else.
A service from before the list still makes a plain take. A new step gets a name here and a higher
`CONTRACT`; the fields and answers there are today stay valid.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from immich_memories.audio.generators.flash_environment import MUSIC_DOCS

CONTRACT = 2
ANY_LENGTH = "any_length"
SCORE_ONLY = "score_only"
GIVEN_SCORE = "given_score"
CAN = (ANY_LENGTH, SCORE_ONLY, GIVEN_SCORE)
# What a service from before 1.2 refuses to go past.
OLD_SERVICE_TAKE_SECONDS = 300

# No take has this id. The service checks the key first, whatever its version: 401 means the key
# is refused, 404 that it is good.
KEY_PROBE = "/v1/takes/key-check"
KEY_REFUSED = (
    "The Flash service refused the key: advanced.ace_step.flash_api_key is missing or is not the "
    "service's own token"
)


@dataclass(frozen=True)
class FlashContract:
    """The contract a service speaks, and what it can do."""

    version: int
    can: frozenset[str]

    @classmethod
    def of(cls, health: Mapping[str, Any]) -> FlashContract:
        """Read `/health`; services from before the contract say `any_length` at most."""
        version, can = health.get("contract"), health.get("can")
        if isinstance(version, int) and isinstance(can, list):
            return cls(version, frozenset(str(name) for name in can))
        return cls(1, frozenset({ANY_LENGTH} if health.get("any_length") else ()))

    @property
    def shapes_songs(self) -> bool:
        """Whether a song can be fitted to its film: its score read first, then played changed."""
        return {SCORE_ONLY, GIVEN_SCORE} <= self.can

    def behind(self) -> str:
        """What films miss with this service and how to fix it; empty when nothing is missing."""
        missing = []
        if ANY_LENGTH not in self.can:
            missing.append(
                f"it makes at most {OLD_SERVICE_TAKE_SECONDS} s of music, so a longer film loops "
                "its song"
            )
        if not self.shapes_songs:
            missing.append("the song isn't shaped to the film")
        if not missing:
            return ""
        return (
            f"The Flash service is older than the app: {', and '.join(missing)}. "
            f"Update Immich Memories on that server ({MUSIC_DOCS})"
        )
