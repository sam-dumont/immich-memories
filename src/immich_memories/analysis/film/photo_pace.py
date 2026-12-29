"""How long a photo stays, from how lively the film is: never longer than the owner's setting.

A photo holds as many beats as it does in a film of medium energy. The livelier film has the
faster beat, so its photos are shorter and more of them fit the same length.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from typing import TYPE_CHECKING, Any

from immich_memories.triage.liveliness import straightened

if TYPE_CHECKING:
    from immich_memories.triage.heads import HeadFact

__all__ = [
    "GROUP_SECONDS",
    "PHOTO_SECONDS",
    "film_energy",
    "paced_photo_seconds",
    "photo_seconds_of",
    "quicker_photos",
]

logger = logging.getLogger(__name__)

# The plan's record of the time its photos were given, when it isn't the setting's.
PHOTO_SECONDS = "photo_seconds"
# And of what it left free for its groups.
GROUP_SECONDS = "group_seconds"
# A shot nobody could read is neither quiet nor lively.
_UNKNOWN = 0.5
# Beats a minute of a film of medium energy, how many more the liveliest has, and the fastest
# its music plays.
_MEDIUM_BPM, _LIVELIER_BPM, _FASTEST_BPM = 109, 68, 130


def film_energy(shots: Sequence[str], read: Mapping[str, HeadFact]) -> float:
    """How lively a film is, from 0 to 1: the average of how its shots look."""
    if not shots:
        return _UNKNOWN
    known = [straightened(read[shot].confidence) if shot in read else _UNKNOWN for shot in shots]
    return min(1.0, max(0.0, sum(known) / len(known)))


def paced_photo_seconds(setting: float, energy: float) -> float:
    """What a photo gets in a film this lively; `setting` is what it gets at most."""
    bpm = min(_FASTEST_BPM, _MEDIUM_BPM + _LIVELIER_BPM * (energy - _UNKNOWN))
    return round(setting * min(1.0, _MEDIUM_BPM / bpm), 2)


def photo_seconds_of(plan: Mapping[str, Any], setting: float) -> float:
    """The time the photos of a plan were given."""
    return float(plan.get(PHOTO_SECONDS, setting))


def quicker_photos(
    shots: Sequence[str],
    setting: float,
    read: Callable[[Sequence[str]], Mapping[str, HeadFact]],
) -> float | None:
    """The shorter time the photos of this cut ask for; None when they keep the setting's."""
    energy = film_energy(shots, read(shots))
    seconds = paced_photo_seconds(setting, energy)
    if seconds >= setting:
        return None
    logger.info(
        "The film's energy is %.2f of 1: a photo stays %.2f s, not %.2f", energy, seconds, setting
    )
    return seconds
