"""What was read about a face on a photo, kept so the next film with it reads nothing again.

A row answers for the exact picture that was read, the face that was asked about and what read it;
read with anything else, it is replaced.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from typing import Generic, NamedTuple, TypeVar

import sqlalchemy as sa
from sqlalchemy.exc import SQLAlchemyError

from immich_memories.db import Store, now_db
from immich_memories.store.batches import bank_rows, id_in, in_chunks

__all__ = ["Asked", "FaceReadings"]

logger = logging.getLogger(__name__)

Reading = TypeVar("Reading")


class Asked(NamedTuple):
    """Which face of which photo, as this picture of it shows it."""

    asset_id: str
    face: str
    picture: str


class FaceReadings(Generic[Reading]):
    """A store that can't be read or written costs another look, never the readings."""

    def __init__(
        self,
        store: Store,
        table: sa.Table,
        column: str,
        read: Callable[[str], Reading | None],
        written: Callable[[Reading | None], str],
    ) -> None:
        self._store, self._table, self._column = store, table, column
        self._read, self._written = read, written

    def known(self, asset_ids: Sequence[str], made_with: str) -> dict[Asked, Reading | None]:
        t = self._table
        found: dict[Asked, Reading | None] = {}
        try:
            with self._store.connect() as connection:
                for some in in_chunks(connection, asset_ids):
                    rows = connection.execute(
                        sa.select(t.c.asset_id, t.c.face, t.c.picture, t.c[self._column]).where(
                            id_in(connection, t.c.asset_id, some), t.c.made_with == made_with
                        )
                    )
                    for asset_id, face, picture, reading in rows:
                        try:
                            found[Asked(asset_id, face, picture)] = self._read(reading)
                        except (KeyError, TypeError, ValueError):
                            logger.debug("A saved row of %s can't be read", t.name)
        except SQLAlchemyError as exc:
            logger.debug("%s can't be read: %s", t.name, type(exc).__name__)
        return found

    def keep(self, readings: Mapping[Asked, Reading | None], made_with: str) -> bool:
        """Whether they are saved."""
        rows = [
            asked._asdict()
            | {
                "made_with": made_with,
                self._column: self._written(reading),
                "written_at": now_db(),
            }
            for asked, reading in readings.items()
        ]
        try:
            bank_rows(self._store, self._table, rows, keys=("asset_id", "face"))
        except SQLAlchemyError as exc:
            logger.debug("%s can't be saved: %s", self._table.name, type(exc).__name__)
            return False
        return True
