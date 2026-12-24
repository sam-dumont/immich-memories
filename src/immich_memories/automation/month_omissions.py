"""Months read without a picture that could not be read, so they are read again once it can.

A month's account is never asked for twice, so a picture repaired in Immich afterwards would
stay out of it for good. What was left out is kept here, one `store_meta` row for the library,
with the account written without it.
"""

from __future__ import annotations

from collections.abc import Collection
from typing import Any

import sqlalchemy as sa

from immich_memories.db import Store, now_db, upsert
from immich_memories.db.tables.store_meta import store_meta
from immich_memories.store.library_catalogue import CatalogueStore

OMISSIONS_RECORD = "month_reading_omissions"


class MonthOmissions:
    """The pictures each month's reading was made without."""

    def __init__(self, store: Store) -> None:
        self._store = store

    def pictures(self, month: str) -> frozenset[str]:
        """What this month's reading was made without; empty when it left nothing out."""
        return frozenset(self._record().get(month, {}).get("pictures", ()))

    def settle(self, month: str, *, account: str | None, left_out: Collection[str]) -> None:
        """Keep what this reading left out, and drop the account an earlier one wrote without
        a picture this one has. `account` is None when nothing usable came of the month."""
        record = self._record()
        earlier = record.pop(month, None)
        if earlier is None and (account is None or not left_out):
            return
        written = earlier["account"] if earlier else None
        if account is not None and written not in (None, account):
            CatalogueStore(self._store).forget_month(written)
        if left_out:
            record[month] = {"pictures": sorted(left_out), "account": account or written}
        with self._store.begin() as connection:
            row = {"key": OMISSIONS_RECORD, "value": record, "updated_at": now_db()}
            upsert(connection, store_meta, [row], ["key"])

    def _record(self) -> dict[str, dict[str, Any]]:
        with self._store.connect() as connection:
            value = connection.execute(
                sa.select(store_meta.c.value).where(store_meta.c.key == OMISSIONS_RECORD)
            ).scalar()
        return dict(value) if isinstance(value, dict) else {}
