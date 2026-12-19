"""Which shots of the cut repeat a neighbour that could share a slot with them (#2468).

A shared slot shows two or three neighbouring shots side by side; two takes of one
picture there is the worst it can do. The final duplicate review keeps some repeats in
the film on purpose (a starred twin, a still beside the video of its scene, a close
family member's only shot), so the slot asks again, with the review's own two readings
and thresholds: the preview hash (`STANDALONE_REPEAT_DISTANCE`) and the scene print
(`SAME_SCENE_SIMILARITY`). Only neighbours a slot could hold are compared.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from immich_memories.analysis.corpus.duplicate_hashing import (
    STANDALONE_REPEAT_DISTANCE,
    hamming_distance,
)
from immich_memories.analysis.selection.final_hash_review import SAME_SCENE_SIMILARITY

__all__ = ["SlotRepeat", "SlotRepeats"]

# A slot holds at most three shots, so a shot can share one with the next two.
_REACH = 2


@dataclass(frozen=True)
class SlotRepeat:
    """Two neighbours read as one picture, and the reading that said so."""

    first: str
    second: str
    hash_distance: int | None
    scene_similarity: float | None


class SlotRepeats:
    """Reads, once per pair, whether two shots of the cut repeat each other."""

    def __init__(
        self,
        thumbnail_hash: Callable[[str], str | None] | None,
        scene_print: Callable[[str], Any] | None,
    ) -> None:
        self._hash = thumbnail_hash or (lambda _asset: None)
        self._print = scene_print or (lambda _asset: None)
        self._hashes: dict[str, str | None] = {}
        self._prints: dict[str, np.ndarray | None] = {}
        self._read: dict[tuple[str, str], SlotRepeat] = {}

    def _digest(self, asset: str) -> str | None:
        if asset not in self._hashes:
            self._hashes[asset] = self._hash(asset) or None
        return self._hashes[asset]

    def _vector(self, asset: str) -> np.ndarray | None:
        if asset not in self._prints:
            vector = self._print(asset)
            norm = float(np.linalg.norm(vector)) if vector is not None else 0.0
            self._prints[asset] = (
                np.asarray(vector, dtype=np.float64) / norm if vector is not None and norm else None
            )
        return self._prints[asset]

    def reading(self, first: str, second: str) -> SlotRepeat:
        """How alike two shots read: their hash distance and scene similarity, when known."""
        key = (first, second) if first < second else (second, first)
        if key not in self._read:
            left, right = self._digest(first), self._digest(second)
            own, theirs = self._vector(first), self._vector(second)
            self._read[key] = SlotRepeat(
                first,
                second,
                hamming_distance(left, right) if left and right else None,
                float(own @ theirs) if own is not None and theirs is not None else None,
            )
        return self._read[key]

    def alike(self, first: str, second: str) -> bool:
        """Whether two shots read as one picture by either of the review's readings."""
        read = self.reading(first, second)
        return (
            read.hash_distance is not None and read.hash_distance <= STANDALONE_REPEAT_DISTANCE
        ) or (read.scene_similarity is not None and read.scene_similarity >= SAME_SCENE_SIMILARITY)

    def neighbours(self, carriers: Sequence[Mapping[str, Any]]) -> list[SlotRepeat]:
        """Every reading between a shot and the next two in capture order."""
        ordered = sorted(carriers, key=lambda row: str(row.get("taken", "")))
        return [
            self.reading(row["asset_id"], after["asset_id"])
            for index, row in enumerate(ordered)
            for after in ordered[index + 1 : index + 1 + _REACH]
        ]

    def mark(self, carriers: Sequence[dict[str, Any]]) -> list[SlotRepeat]:
        """Write on each carrier the neighbours it repeats (`repeats`); return every reading."""
        readings = self.neighbours(carriers)
        repeated: dict[str, list[str]] = {}
        for read in readings:
            if self.alike(read.first, read.second):
                repeated.setdefault(read.first, []).append(read.second)
                repeated.setdefault(read.second, []).append(read.first)
        for row in carriers:
            row["repeats"] = sorted(repeated.get(row["asset_id"], ()))
        return readings
