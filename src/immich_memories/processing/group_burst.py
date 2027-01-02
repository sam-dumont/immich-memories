"""A burst plays in capture order, then holds on the photo the film chose."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Any

import cv2
import numpy as np

from immich_memories.processing.group_curves import FRAME
from immich_memories.processing.group_scene import (
    MOST_ENLARGED,
    Crop,
    Ground,
    GroupMoments,
    MainPicture,
    Moment,
    Place,
    Pose,
    ScenePicture,
    holds,
    main_faces,
    placed,
)

__all__ = ["burst", "steadied"]

_PREVIEW_SIDE = 256
_MIN_RESPONSE = 0.15
# Any more shake takes too much of the subject with it when we crop the edges.
_MAX_SHIFT = 0.08


def steadied(previews: Sequence[np.ndarray]) -> list[tuple[float, float]] | None:
    """How far each picture moved from the first (the film's photo), in shares of its sides.
    Keep the plain burst if even one picture moves too far or doesn't match."""
    rows, columns = previews[0].shape[:2]
    scale = _PREVIEW_SIDE / max(rows, columns)
    width, height = max(1, round(columns * scale)), max(1, round(rows * scale))

    def grey(image: np.ndarray) -> np.ndarray:
        small = cv2.resize(image, (width, height), interpolation=cv2.INTER_AREA).astype(np.float32)
        return cv2.cvtColor(small, cv2.COLOR_RGB2GRAY) if small.ndim == 3 else small

    photo = grey(previews[0])
    shifts = [(0.0, 0.0)]
    for member in previews[1:]:
        (dx, dy), response = cv2.phaseCorrelate(photo, grey(member))
        x, y = dx / width, dy / height
        if response < _MIN_RESPONSE or max(abs(x), abs(y)) > _MAX_SHIFT:
            return None
        shifts.append((x, y))
    return shifts


def _crops(
    photo: MainPicture, pictures: Sequence[ScenePicture], shifts: list[tuple[float, float]]
) -> list[Crop] | None:
    # Leave the same margin all round so even an off-centre crop fits, without stretching it.
    size = 1 - 2 * max(max(abs(x), abs(y)) for x, y in shifts)
    shared = Crop(width=size, height=size).part(photo.crop)
    crops = []
    for n, (picture, (dx, dy)) in enumerate(zip(pictures, shifts, strict=True)):
        crop = replace(shared, x=shared.x + dx, y=shared.y + dy)
        if n != photo.index and photo.width / crop.width > MOST_ENLARGED * picture.pixels:
            return None
        if not all(holds(crop, face) for face in main_faces(picture)):
            return None
        crops.append(crop)
    return crops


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
    look: dict[str, Any],
    photo: MainPicture,
) -> _Burst:
    """Follow the background through each turn when every picture can keep its faces."""
    shifts = look.get("shifts")
    crops = _crops(photo, pictures, shifts) if shifts else None
    turns = [
        replace(photo.whole, index=n, crop=crop)
        for n, crop in enumerate(crops or [photo.crop] * len(pictures))
    ]
    turns.append(turns.pop(photo.index))
    return _Burst(tuple(turns), 0.12 if int(look["seed"]) % 2 else 0.1)
