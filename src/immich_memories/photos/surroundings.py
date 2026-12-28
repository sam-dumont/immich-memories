"""Where along a photo there is something to see besides its people.

A wall, a sky or a lawn is most of its photo and says little; a sunshade, a table laid for a party
or the others in a race are small and tell what it is about. The patches read to find the heads tell
them apart: what is usual in a photo looks like the rest of it.
"""

from __future__ import annotations

import numpy as np

from immich_memories.analysis.facts.framing_target import Surroundings

__all__ = ["surroundings"]


def surroundings(features: np.ndarray) -> Surroundings:
    """How much stands out in each column and each row of patches, one unit vector per patch."""
    alike = features @ features.mean(axis=(0, 1))
    stands_out = np.clip(np.median(alike) - alike, 0, None)
    total = float(stands_out.sum())
    if total <= 1e-6 * stands_out.size:
        return Surroundings()
    return Surroundings(*(_parts(stands_out.sum(side) / total) for side in (0, 1)))


def _parts(shares: np.ndarray) -> tuple[float, ...]:
    # Rounded, since they are kept in the store.
    return tuple(round(float(share), 4) for share in shares)
