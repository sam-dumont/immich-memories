"""Where people stand on photos, kept so the next film with them reads nothing again.

A row answers for the exact picture that was read, the face that was asked about and the model that
read it; read with anything else, it is replaced.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from typing import NamedTuple

import sqlalchemy as sa
from sqlalchemy.exc import SQLAlchemyError

from immich_memories.db import Store, now_db
from immich_memories.db.tables import person_bodies
from immich_memories.photos.body_outlines import Body, read_body, written_body
from immich_memories.store.batches import bank_rows, id_in, in_chunks

__all__ = ["Asked", "PersonBodies"]

logger = logging.getLogger(__name__)


class Asked(NamedTuple):
    """Which body: under which face of which photo, as this picture of it shows it."""

    asset_id: str
    face: str
    picture: str


class PersonBodies:
    """A store that can't be read or written costs another look, never the bodies."""

    def __init__(self, store: Store) -> None:
        self._store = store

    def known(self, asset_ids: Sequence[str], made_with: str) -> dict[Asked, Body | None]:
        t = person_bodies
        found: dict[Asked, Body | None] = {}
        try:
            with self._store.connect() as connection:
                for some in in_chunks(connection, asset_ids):
                    rows = connection.execute(
                        sa.select(t.c.asset_id, t.c.face, t.c.picture, t.c.body).where(
                            id_in(connection, t.c.asset_id, some), t.c.made_with == made_with
                        )
                    )
                    for asset_id, face, picture, body in rows:
                        try:
                            found[Asked(asset_id, face, picture)] = read_body(body)
                        except (KeyError, TypeError, ValueError):
                            logger.debug("A saved outline can't be read")
        except SQLAlchemyError as exc:
            logger.debug("Saved outlines can't be read: %s", type(exc).__name__)
        return found

    def keep(self, bodies: Mapping[Asked, Body | None], made_with: str) -> bool:
        """Whether they are saved."""
        rows = [
            asked._asdict()
            | {"made_with": made_with, "body": written_body(body), "written_at": now_db()}
            for asked, body in bodies.items()
        ]
        try:
            bank_rows(self._store, person_bodies, rows, keys=("asset_id", "face"))
        except SQLAlchemyError as exc:
            logger.debug("Outlines can't be saved: %s", type(exc).__name__)
            return False
        return True
