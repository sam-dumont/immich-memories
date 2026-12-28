"""Where the eyes of a face are on photos."""

from __future__ import annotations

from immich_memories.db import Store
from immich_memories.db.tables import photo_eyes
from immich_memories.photos.face_eyes import SeenEyes, read_eyes, written_eyes
from immich_memories.store.face_readings import FaceReadings

__all__ = ["PhotoEyes"]


class PhotoEyes(FaceReadings[SeenEyes]):
    """The eyes of a face; None when nothing was found there."""

    def __init__(self, store: Store) -> None:
        super().__init__(store, photo_eyes, "eyes", read_eyes, written_eyes)
