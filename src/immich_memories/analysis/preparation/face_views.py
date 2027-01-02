"""How clearly the pictures of one library show their faces, read once and kept.

Where the faces are comes from the store, which knows them for pictures that name somebody. For
people without a name Immich is asked. How sharp they are needs the picture, so the preview the
run already uses is read. Both only for pictures compared with another one of their moment.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from typing import Any

import sqlalchemy as sa
from sqlalchemy.exc import SQLAlchemyError

from immich_memories.analysis.clips.bound_sample import source_metadata_digest
from immich_memories.analysis.facts.clearest_face import FaceView, face_view
from immich_memories.analysis.facts.subject_framing import FaceBox
from immich_memories.analysis.preparation.subject_sharpness import (
    FACE_DETAIL_METHOD,
    face_sharpness,
)
from immich_memories.db import Store
from immich_memories.db.tables import face_boxes
from immich_memories.store.batches import id_in, in_chunks
from immich_memories.store.cut_measurements import PendingMeasurements, banked_motion_residuals

# A face nobody could measure is neither sharp nor blurred.
_UNKNOWN = 0.5


class FaceViews:
    """Answers `FaceView` for a film's pictures; `flush` keeps what it measured."""

    def __init__(
        self,
        store: Store,
        assets: Mapping[str, Any],
        read_preview: Callable[[str], bytes | None],
        subjects: Collection[str] = (),
        read_faces: Callable[[Any], Sequence[tuple[float, float, float, float]]] = lambda _a: (),
    ) -> None:
        self._store, self._assets, self._read_preview = store, assets, read_preview
        self._read_faces = read_faces
        self._subjects = frozenset(subjects)
        self._faces: dict[str, list[FaceBox]] | None = None
        self._banked: dict[str, dict[str, Any]] = {}
        self._pending = PendingMeasurements(store)
        self._views: dict[str, FaceView] = {}

    def __call__(self, asset_id: str) -> FaceView:
        if asset_id not in self._views:
            self._views[asset_id] = self._view(asset_id)
        return self._views[asset_id]

    def flush(self) -> None:
        """A measurement that can't be kept is made again by the next film."""
        try:
            self._pending.flush()
        except SQLAlchemyError:
            return

    def _view(self, asset_id: str) -> FaceView:
        if self._faces is None:
            self._faces = _stored_faces(self._store, list(self._assets))
            digests = {a: source_metadata_digest(self._assets[a]) for a in self._assets}
            self._banked = banked_motion_residuals(self._store, digests, FACE_DETAIL_METHOD)
        faces = self._faces.get(asset_id) or self._unnamed(asset_id)
        if not faces:
            return FaceView()
        return face_view(faces, self._sharp(asset_id, faces), self._shown_subjects(asset_id))

    def _unnamed(self, asset_id: str) -> list[FaceBox]:
        asset = self._assets[asset_id]
        if not (asset.people or asset.faces):
            return []
        return [FaceBox(*box, named=False) for box in self._read_faces(asset)]

    def _shown_subjects(self, asset_id: str) -> set[str] | None:
        if not self._subjects:
            return None
        return {
            person.id
            for person in self._assets[asset_id].people or ()
            if person.id in self._subjects or person.name in self._subjects
        }

    def _sharp(self, asset_id: str, faces: Sequence[FaceBox]) -> list[float]:
        places = [f"{f.x1:.4f} {f.y1:.4f} {f.x2:.4f} {f.y2:.4f}" for f in faces]
        known = self._banked.get(asset_id, {}).get("sharp", {})
        if not all(place in known for place in places):
            preview = self._read_preview(asset_id)
            if not preview:
                return [_UNKNOWN] * len(faces)
            boxes = [(f.x1, f.y1, f.x2, f.y2) for f in faces]
            try:
                sharp = face_sharpness(preview, boxes)
            except (OSError, ValueError):
                # A truncated JPEG can pass header verification. Retry a repaired preview next time.
                return [_UNKNOWN] * len(faces)
            known = dict(zip(places, sharp, strict=True))
            self._pending.motion_residual(
                asset_id=asset_id,
                producer=FACE_DETAIL_METHOD,
                source_digest=source_metadata_digest(self._assets[asset_id]),
                measured={"sharp": known},
            )
        return [_UNKNOWN if known[place] is None else float(known[place]) for place in places]


def _stored_faces(store: Store, asset_ids: Sequence[str]) -> dict[str, list[FaceBox]]:
    b = face_boxes
    found: dict[str, list[FaceBox]] = {}
    with store.connect() as connection:
        for some in in_chunks(connection, asset_ids):
            rows = connection.execute(
                sa.select(b.c.asset_id, b.c.x1, b.c.y1, b.c.x2, b.c.y2, b.c.named, b.c.person_id)
                .where(id_in(connection, b.c.asset_id, some))
                .order_by(b.c.asset_id, b.c.ordinal)
            )
            for asset_id, x1, y1, x2, y2, named, person_id in rows:
                found.setdefault(asset_id, []).append(
                    FaceBox(x1, y1, x2, y2, named=bool(named), person_id=person_id or None)
                )
    return found
