"""A burst plays in capture order, then holds on the photo the film chose."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, replace

from immich_memories.processing.group_curves import FRAME
from immich_memories.processing.group_scene import (
    Ground,
    GroupMoments,
    MainPicture,
    Moment,
    Place,
    Pose,
    ScenePicture,
    placed,
)

__all__ = ["burst"]


@dataclass(frozen=True, slots=True)
class _Burst:
    turns: tuple[Pose, ...]
    interval: float

    @property
    def grounds(self) -> tuple[Ground, ...]:
        return (Ground(self.turns[-1].index, shown=True),)

    @property
    def places(self) -> tuple[Place, ...]:
        return placed(self.turns)

    @property
    def stands(self) -> tuple[float, float]:
        return (len(self.turns) - 1) * self.interval, math.inf

    @property
    def alone(self) -> tuple[float, float]:
        return self.stands

    def at(self, t: float) -> Moment:
        # Cut on the nearest frame. The song may move the cut into the burst, never its pace.
        index = min(int((t + FRAME / 2) / self.interval), len(self.turns) - 1)
        return Moment((self.turns[index],))


def burst(
    canvas: tuple[float, float],
    pictures: Sequence[ScenePicture],
    moments: GroupMoments,
    look: dict[str, float],
    photo: MainPicture,
) -> _Burst:
    """Keep the same crop and background through every turn, even when a face moves."""
    whole = photo.whole
    others = (replace(whole, index=n) for n in range(len(pictures)) if n != photo.index)
    return _Burst((*others, whole), 0.12 if int(look["seed"]) % 2 else 0.1)
