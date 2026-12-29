"""Quick stills: pictures that take turns on the whole screen, two beats each. Each one cuts in on its
beat and has one slow, even zoom until the next, in or out."""

from __future__ import annotations

import math
import random
from collections.abc import Sequence
from dataclasses import dataclass

from immich_memories.processing.group_curves import FRAME
from immich_memories.processing.group_scene import (
    Ground,
    GroupMoments,
    MainPicture,
    Moment,
    Place,
    ScenePicture,
    full_screen,
    placed,
)

__all__ = ["quick_stills"]

# A cut shows on the frame nearest to its beat.
_NEAREST = FRAME / 2
# How much of a still its move takes in, inwards or outwards.
_ZOOM = 1.03


@dataclass(frozen=True, slots=True)
class _Turn:
    """One picture's time on the screen."""

    photo: MainPicture
    starts: float
    lasts: float


@dataclass(frozen=True, slots=True)
class _QuickStills:
    turns: tuple[_Turn, ...]

    @property
    def grounds(self) -> tuple[Ground, ...]:
        return tuple(Ground(turn.photo.index, shown=True) for turn in self.turns)

    @property
    def places(self) -> tuple[Place, ...]:
        return placed([turn.photo.whole for turn in self.turns])

    @property
    def stands(self) -> tuple[float, float]:
        return self.turns[-1].starts, math.inf

    @property
    def alone(self) -> tuple[float, float]:
        """While it is on the film's own photo."""
        return 0.0, self.turns[1].starts

    def at(self, t: float) -> Moment:
        number = max(
            n for n, turn in enumerate(self.turns) if n == 0 or turn.starts <= t + _NEAREST
        )
        turn = self.turns[number]
        return Moment((turn.photo.alone(t - turn.starts, turn.lasts),), ground=number)


def quick_stills(
    canvas: tuple[float, float],
    pictures: Sequence[ScenePicture],
    moments: GroupMoments,
    look: dict[str, float],
    photo: MainPicture,
) -> _QuickStills:
    """`photo` first, then each other one from its beat to the next."""
    others = [n for n in range(len(pictures)) if n != photo.index]
    if not others or len(moments.beats) != len(others):
        raise ValueError("Quick stills need a beat for each picture")
    rng = random.Random(int(look["seed"]))
    photos = [photo, *(full_screen(n, pictures[n].key, pictures[n], canvas) for n in others)]
    starts = [0.0, *moments.beats, moments.seconds]
    turns = []
    for number, shown in enumerate(photos):
        # Its slow zoom is timed to go on a little past the cut.
        lasts = starts[number + 1] - starts[number] + FRAME
        # The film's own photo too: the move of a whole shot would race by in two beats.
        zooming = shown.zooming(_ZOOM, lasts, out=rng.random() < 0.5)
        turns.append(_Turn(zooming, starts[number], lasts))
    return _QuickStills(tuple(turns))
