"""What each photo shows beyond the faces Immich has, so a photo is searched once.

That is the heads it has no face for, how far the main person reaches, and where the rest of it has
something to see.

A photo has one row, whatever films it is in. It answers for the exact picture that was read, and
for the finder that read it: anything else is searched again and replaces it, so nothing is left
behind to clean up.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping, Sequence
from typing import Any

import sqlalchemy as sa
from sqlalchemy.exc import SQLAlchemyError

from immich_memories.analysis.facts.framing_target import Surroundings
from immich_memories.db import Store, now_db
from immich_memories.db.tables import photo_heads
from immich_memories.photos.found_heads import Head, Seen
from immich_memories.photos.main_outline import Outline
from immich_memories.store.batches import bank_rows, id_in, in_chunks

__all__ = ["PhotoHeads", "seen_from", "seen_record"]

logger = logging.getLogger(__name__)


class PhotoHeads:
    """A store that can't be read or written costs a search, never the heads."""

    def __init__(self, store: Store) -> None:
        self._store = store

    def found(self, finder: str, asset_ids: Sequence[str]) -> dict[str, tuple[str, Seen]]:
        """By photo: the picture that was read, and what it showed."""
        t = photo_heads
        found: dict[str, tuple[str, Seen]] = {}
        try:
            with self._store.connect() as connection:
                for some in in_chunks(connection, asset_ids):
                    asked = sa.select(t.c.asset_id, t.c.picture, t.c.heads).where(
                        t.c.made_with == finder, id_in(connection, t.c.asset_id, some)
                    )
                    for asset_id, picture, told in connection.execute(asked):
                        if (seen := _seen(told)) is not None:
                            found[str(asset_id)] = str(picture), seen
        except SQLAlchemyError as exc:
            logger.debug("Saved heads can't be read: %s", type(exc).__name__)
        return found

    def keep(self, finder: str, asset_id: str, picture: str, seen: Seen) -> None:
        row = {
            "asset_id": asset_id,
            "made_with": finder,
            "picture": picture,
            "heads": json.dumps(seen_record(seen)),
            "written_at": now_db(),
        }
        try:
            bank_rows(self._store, photo_heads, [row], keys=("asset_id",))
        except SQLAlchemyError as exc:
            logger.debug("Heads can't be saved: %s", type(exc).__name__)


def seen_record(seen: Seen) -> dict[str, Any]:
    """What a photo shows, as JSON values; no list of heads when nobody could look for any."""
    heads = seen.heads
    return {
        "heads": None if heads is None else [[*head.box, head.area] for head in heads],
        "outline": seen.outline,
        "surroundings": seen.surroundings,
        "whole_heads": seen.whole_heads,
        "thing": seen.thing,
    }


def seen_from(record: Mapping[str, Any]) -> Seen:
    """What `seen_record` wrote. Raises `KeyError`, `TypeError` or `ValueError` on anything else."""
    heads = record["heads"]
    outline = record["outline"]
    thing = record.get("thing")
    across, down = (tuple(map(float, side)) for side in record["surroundings"])
    return Seen(
        None
        if heads is None
        else tuple(
            Head((float(left), float(top), float(right), float(bottom)), float(area))
            for left, top, right, bottom, area in heads
        ),
        None if outline is None else Outline(*map(_box, outline)),
        Surroundings(across, down),
        # What an app before 1.3 told says nothing of these two.
        tuple(map(_box, record.get("whole_heads", ()))),
        None if thing is None else _box(thing),
    )


def _seen(told: str) -> Seen | None:
    try:
        return seen_from(json.loads(told))
    except (KeyError, TypeError, ValueError):
        logger.debug("What a photo showed can't be read")
        return None


def _box(told: Sequence[float]) -> tuple[float, float, float, float]:
    left, top, right, bottom = map(float, told)
    return left, top, right, bottom
