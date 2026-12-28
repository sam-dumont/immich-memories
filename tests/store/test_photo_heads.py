"""The heads found on a photo come back as they were, on every backend."""

from __future__ import annotations

import pytest
import sqlalchemy as sa

from immich_memories.analysis.facts.framing_target import Surroundings
from immich_memories.db.tables import photo_heads
from immich_memories.photos.found_heads import Head, Seen
from immich_memories.photos.main_outline import Outline
from immich_memories.store.photo_heads import PhotoHeads

LEFT = Head((0.1, 0.25, 0.2, 0.5), 0.0125)
SEEN = Seen((LEFT,))
WHOLE = Seen((LEFT,), Outline(LEFT.box, (0.05, 0.2, 0.4, 1.0)), Surroundings((0.25, 0.75), (1.0,)))


def _rows(store) -> int:
    with store.connect() as connection:
        return connection.execute(sa.select(sa.func.count()).select_from(photo_heads)).scalar_one()


@pytest.mark.parametrize("seen", [SEEN, WHOLE, Seen()], ids=["a head", "an outline", "nobody"])
def test_what_was_found_is_known_exactly_the_next_time(store, seen):
    PhotoHeads(store).keep("finder", "photo", "picture", seen)

    assert PhotoHeads(store).found("finder", ["photo", "other"]) == {"photo": ("picture", seen)}


def test_what_another_finder_found_is_replaced_so_the_store_keeps_one_row_a_photo(store):
    bank = PhotoHeads(store)
    for finder in range(5):
        bank.keep(f"finder-{finder}", "photo", "picture", SEEN)

    assert _rows(store) == 1
    assert bank.found("finder-0", ["photo"]) == {}
    assert bank.found("finder-4", ["photo"]) == {"photo": ("picture", SEEN)}


def test_a_row_that_can_t_be_read_costs_that_photo_alone(store):
    bank = PhotoHeads(store)
    bank.keep("finder", "good", "picture", SEEN)
    bank.keep("finder", "bad", "picture", SEEN)
    with store.begin() as connection:
        connection.execute(
            sa.update(photo_heads)
            .where(photo_heads.c.asset_id == "bad")
            .values(heads='{"heads": [["x"]]}')
        )

    assert set(bank.found("finder", ["good", "bad"])) == {"good"}


def test_a_store_that_fails_costs_only_the_saving(store):
    with store.begin() as connection:
        photo_heads.drop(connection)

    PhotoHeads(store).keep("finder", "photo", "picture", SEEN)

    assert PhotoHeads(store).found("finder", ["photo"]) == {}
