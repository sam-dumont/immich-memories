"""Faces read on demand: Immich's face detection for pictures preparation never read faces for.

Preparation reads where each face sits only on pictures that name somebody (#2327). A request
for no people needs the rest too, so it reads them here, through the same faces endpoint, and
banks every answer the way preparation does: each picture is paid for once, a zero included.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any, Protocol

from immich_memories.analysis.facts.subject_framing import FaceBox, face_boxes_of
from immich_memories.analysis.preparation.bounded_reads import read_each
from immich_memories.db import Store
from immich_memories.store.editorial_preparation import remember_faces

# Pictures per write, as preparation banks them: a stop costs at most this many reads.
_BANK_BATCH = 256


class _Faces(Protocol):
    def get_asset_faces(self, asset_id: str) -> Sequence[Any]: ...


class ImmichFaceReader:
    """`FaceReader` against Immich: how many faces each picture holds, banked as read."""

    def __init__(
        self,
        immich: _Faces,
        store: Store,
        *,
        workers: int = 4,
        check: Callable[[], None] = lambda: None,
    ) -> None:
        self._immich = immich
        self._store = store
        self._workers = workers
        self._check = check

    def face_counts(self, asset_ids: Sequence[str]) -> Mapping[str, int]:
        """The face count of every picture Immich answered for; a failed read is left out."""
        counts: dict[str, int] = {}
        read: dict[str, Sequence[FaceBox]] = {}
        answers = read_each(asset_ids, self._boxes, workers=self._workers, check=self._check)
        try:
            for asset_id, boxes, exc in answers:
                if exc is not None or boxes is None:
                    continue
                read[asset_id] = boxes
                counts[asset_id] = len(boxes)
                if len(read) >= _BANK_BATCH:
                    remember_faces(self._store, read)
                    read.clear()
        finally:
            remember_faces(self._store, read)
        return counts

    def _boxes(self, asset_id: str) -> tuple[FaceBox, ...]:
        return face_boxes_of(self._immich.get_asset_faces(asset_id))
