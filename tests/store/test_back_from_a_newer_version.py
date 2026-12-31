"""A store a newer version upgraded and left fit for this one: used as it is, nothing lost."""

from __future__ import annotations

from pathlib import Path

import pytest
import sqlalchemy as sa

from immich_memories.db import Store, StoreLocation, close_stores, open_store
from immich_memories.db.backup import backup_store, restore_store
from immich_memories.db.copy import copy_store
from immich_memories.db.inventory import digests, recorded_revisions
from immich_memories.db.migrate import VERSION_TABLE, heads
from immich_memories.db.newer_store import StoreFromNewerVersion, compatibility_table
from immich_memories.db.status import store_status
from immich_memories.db.store import unmigrated_store
from immich_memories.settings_store import SettingsStore

LATER = "9999_later"


def _found_later(store: Store) -> sa.Table:
    """A table of the newer version, shaped like 1.3's: rows of its own and an index."""
    return sa.Table(
        "found_later",
        sa.MetaData(schema=store.schema),
        sa.Column("id", sa.String, primary_key=True),
        sa.Column("name", sa.String, nullable=False, index=True),
    )


def _use_with_the_newer_version(location: StoreLocation, *, oldest: str | None) -> None:
    """What 1.3 does to a store: a table more, its own revision, the word on who can still use it."""
    store = unmigrated_store(location)
    version = sa.table(VERSION_TABLE, sa.column("version_num"), schema=store.schema)
    later, compatibility = _found_later(store), compatibility_table(store.schema)
    with store.begin() as connection:
        later.create(connection)
        connection.execute(sa.insert(later).values(id="a", name="a concert"))
        connection.execute(sa.update(version).values(version_num=LATER))
        compatibility.create(connection)
        if oldest is not None:
            connection.execute(sa.insert(compatibility).values(oldest_revision=oldest))
    store.engine.dispose()


def _settings(location: StoreLocation) -> SettingsStore:
    return SettingsStore(open_store(location=location), None)


def _state(location: StoreLocation) -> tuple[tuple[str, ...], list[tuple]]:
    store = unmigrated_store(location)
    try:
        with store.connect() as connection:
            return (
                recorded_revisions(connection, store.schema),
                [tuple(row) for row in connection.execute(sa.select(_found_later(store)))],
            )
    finally:
        store.engine.dispose()


@pytest.fixture
def came_back(location: StoreLocation) -> StoreLocation:
    _settings(location).save({"defaults.target_duration_seconds": 90})
    close_stores()
    _use_with_the_newer_version(location, oldest=heads()[0])
    return location


def test_it_opens_without_a_migration_and_reads_and_writes(came_back: StoreLocation) -> None:
    store = open_store(location=came_back)

    assert store.applied == ()
    saved = _settings(came_back)
    assert saved.values() == {"defaults.target_duration_seconds": 90}
    saved.save({"output.crf": 20})

    close_stores()
    assert _settings(came_back).stored_keys() == {"defaults.target_duration_seconds", "output.crf"}
    # The newer version finds its own revision and its own rows, so it has nothing to do again.
    assert _state(came_back) == ((LATER,), [("a", "a concert")])


@pytest.mark.parametrize("oldest", [LATER, None])
def test_it_refuses_when_the_newer_version_did_more_than_add(
    location: StoreLocation, oldest: str | None
) -> None:
    open_store(location=location)
    close_stores()
    _use_with_the_newer_version(location, oldest=oldest)

    with pytest.raises(StoreFromNewerVersion):
        open_store(location=location)

    assert _state(location) == ((LATER,), [("a", "a concert")])


def test_a_backup_made_here_keeps_what_the_newer_version_wrote(
    came_back: StoreLocation, tmp_path: Path
) -> None:
    store = open_store(location=came_back)
    with store.connect() as connection:
        before = digests(connection)
    backup_store(store, tmp_path / "copy")
    _settings(came_back).save({"output.crf": 20})

    restore_store(came_back, tmp_path / "copy", force=True)

    with open_store(location=came_back).connect() as connection:
        assert digests(connection) == before
    close_stores()
    assert _state(came_back) == ((LATER,), [("a", "a concert")])


def test_copying_to_another_store_is_for_the_newer_version(
    came_back: StoreLocation, tmp_path: Path
) -> None:
    ours = open_store(location=came_back)
    other = open_store(location=StoreLocation(url=f"sqlite:///{tmp_path / 'other.db'}"))

    for source, target in ((ours, other), (other, ours)):
        with pytest.raises(StoreFromNewerVersion, match="store copy"):
            copy_store(source, target, force=True)

    assert _settings(came_back).stored_keys() == {"defaults.target_duration_seconds"}
    close_stores()
    assert _state(came_back) == ((LATER,), [("a", "a concert")])


def test_the_status_reads_it(came_back: StoreLocation) -> None:
    status = store_status(came_back)

    assert status.revisions == (LATER,)
    assert status.counts["settings"] == 1
