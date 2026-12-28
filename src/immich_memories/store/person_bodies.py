"""Where people stand on photos."""

from __future__ import annotations

from immich_memories.db import Store
from immich_memories.db.tables import person_bodies
from immich_memories.photos.body_outlines import Body, read_body, written_body
from immich_memories.store.face_readings import Asked, FaceReadings

__all__ = ["Asked", "PersonBodies"]


class PersonBodies(FaceReadings[Body]):
    """The body under a face; None when they aren't whole on the photo."""

    def __init__(self, store: Store) -> None:
        super().__init__(store, person_bodies, "body", read_body, written_body)
