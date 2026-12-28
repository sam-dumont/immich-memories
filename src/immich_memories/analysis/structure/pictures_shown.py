"""Whether a picture repeats one already shown, asked against a whole film at once.

The readings and their limits are the duplicate review's (`selection.final_hash_review`). A
shared slot compares its two neighbours; an extra picture is compared with every shot of the
film and every extra picture taken before it, so each picture is read once and kept as a number.

Pictures of a theme are many days at one place, which look alike and are no repeats. Between two of
them, taken on different days, only a copy is one (`copies`).
"""

from __future__ import annotations

from collections.abc import Callable
from math import inf, nan
from typing import Any, NamedTuple

import numpy as np

from immich_memories.analysis.corpus.duplicate_hashing import STANDALONE_REPEAT_DISTANCE
from immich_memories.analysis.selection.final_hash_review import SAME_SCENE_SIMILARITY

# Two previews this close may still show two days at one place: they are copies when their scene
# prints are as good as the same too.
_SAME_PICTURE = 0.90


class _Reading(NamedTuple):
    bits: int | None
    print: np.ndarray | None


class PicturesShown:
    """The pictures a viewer sees, and whether another one repeats any of them."""

    def __init__(
        self,
        thumbnail_hash: Callable[[str], str | None],
        scene_print: Callable[[str], Any] | None,
    ) -> None:
        self._scenes: dict[str, np.ndarray] = {}
        self._hash, self._print = thumbnail_hash, scene_print or (lambda _asset_id: None)
        self._readings: dict[str, _Reading] = {}
        self._bits: list[int] = []
        # One row per scene print, doubled when full, so comparing never copies them.
        self._prints: np.ndarray | None = None
        self._printed = 0

    def _read(self, asset_id: str) -> _Reading:
        if asset_id not in self._readings:
            digest = self._hash(asset_id)
            vector = self._print(asset_id) if digest else None
            norm = float(np.linalg.norm(vector)) if vector is not None else 0.0
            self._readings[asset_id] = _Reading(
                int(digest, 16) if digest else None,
                np.asarray(vector, dtype=np.float64) / norm if norm else None,
            )
        return self._readings[asset_id]

    def readable(self, asset_id: str) -> bool:
        """Whether its preview could be read; one that can't is never known to be new."""
        try:
            return self._read(asset_id).bits is not None
        except Exception:  # WHY: an extra picture whose preview fails is left out, nothing more
            return False

    def add(self, asset_id: str) -> None:
        if not self.readable(asset_id):
            return
        bits, vector = self._read(asset_id)
        if bits is not None:
            self._bits.append(bits)
        if vector is not None:
            self._add_print(vector)

    def _add_print(self, vector: np.ndarray) -> None:
        if self._prints is None:
            self._prints = np.zeros((64, vector.size))
        elif self._printed == len(self._prints):
            self._prints = np.vstack([self._prints, np.zeros_like(self._prints)])
        self._prints[self._printed] = vector
        self._printed += 1

    def copies(self, asset_id: str, other: str) -> bool:
        """Whether one of the two is a copy or a near copy of the other."""
        a, b = self._read(asset_id).bits, self._read(other).bits
        return a is None or b is None or (a ^ b).bit_count() <= STANDALONE_REPEAT_DISTANCE

    def repeats(self, asset_id: str) -> bool:
        """Whether it is a copy, a near copy or another view of the scene of a picture shown."""
        bits, vector = self._read(asset_id)
        if bits is not None and any(
            (bits ^ shown).bit_count() <= STANDALONE_REPEAT_DISTANCE for shown in self._bits
        ):
            return True
        if vector is None or self._prints is None:
            return False
        alike = self._prints[: self._printed] @ vector
        return bool(alike.max() >= SAME_SCENE_SIMILARITY)

    def alike(self, one: str, other: str) -> bool:
        """What `repeats` asks, of two pictures."""
        distance, likeness = self._compared(one, other)
        return distance <= STANDALONE_REPEAT_DISTANCE or likeness >= SAME_SCENE_SIMILARITY

    def one_picture(self, one: str, other: str) -> bool:
        """Whether two are one picture, and not two days at one place."""
        distance, likeness = self._compared(one, other)
        return distance <= STANDALONE_REPEAT_DISTANCE and not likeness < _SAME_PICTURE

    def _compared(self, one: str, other: str) -> tuple[float, float]:
        """How far apart two previews are, and how much their scenes look alike; the scene is not
        a number where one has no print."""
        (bits, vector), (other_bits, there) = self._read(one), self._read(other)
        apart = inf if bits is None or other_bits is None else (bits ^ other_bits).bit_count()
        return apart, nan if vector is None or there is None else float(vector @ there)

    def print_of(self, asset_id: str) -> np.ndarray | None:
        """Its scene print, at length one; None when it has none or can't be read."""
        return self._read(asset_id).print if self.readable(asset_id) else None

    def scene_of(self, asset_id: str) -> str:
        """The first picture asked about that shows the same kind of scene, itself when it is the
        first; "" without a scene print."""
        vector = self.print_of(asset_id)
        if vector is None:
            return ""
        alike = {name: float(vector @ first) for name, first in self._scenes.items()}
        nearest = max(alike, key=lambda name: alike[name], default="")
        if nearest and alike[nearest] >= SAME_SCENE_SIMILARITY:
            return nearest
        self._scenes[asset_id] = vector
        return asset_id
