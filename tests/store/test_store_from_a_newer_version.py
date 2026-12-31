"""A database a newer version upgraded: said in one sentence, with the way back that works."""

from __future__ import annotations

from pathlib import Path

import pytest
import sqlalchemy as sa
from click.testing import CliRunner

from immich_memories.cli import main
from immich_memories.db import StoreLocation, close_stores, open_store
from immich_memories.db.backup import BackupError, backup_store, restore_store
from immich_memories.db.migrate import VERSION_TABLE
from immich_memories.db.newer_store import StoreFromNewerVersion, compatibility_table
from immich_memories.db.store import unmigrated_store


def _upgraded_by_a_newer_version(location: StoreLocation) -> None:
    """The tables and the revision a later release adds, one that this version can't work with."""
    store = unmigrated_store(location)
    later = sa.table(VERSION_TABLE, sa.column("version_num"), schema=store.schema)
    unknown = sa.Table(
        "from_the_future", sa.MetaData(schema=store.schema), sa.Column("id", sa.Integer)
    )
    with store.begin() as connection:
        unknown.create(connection)
        connection.execute(sa.update(later).values(version_num="9999_later"))
        connection.execute(
            sa.update(compatibility_table(store.schema)).values(oldest_revision="9999_later")
        )
    store.engine.dispose()


@pytest.fixture
def older_store(location: StoreLocation) -> StoreLocation:
    open_store(location=location)
    close_stores()
    return location


def test_opening_it_says_what_to_do_and_changes_nothing(older_store: StoreLocation) -> None:
    _upgraded_by_a_newer_version(older_store)

    with pytest.raises(StoreFromNewerVersion) as refused:
        open_store(location=older_store)

    message = str(refused.value)
    assert "newer version" in message
    assert "store restore --from" in message
    store = unmigrated_store(older_store)
    with store.connect() as connection:
        assert sa.inspect(connection).has_table("from_the_future", schema=store.schema)
    store.engine.dispose()


def test_a_backup_from_before_goes_back_in_with_force(
    older_store: StoreLocation, tmp_path: Path
) -> None:
    backup = tmp_path / "before"
    backup_store(open_store(location=older_store), backup)
    close_stores()
    _upgraded_by_a_newer_version(older_store)

    restore_store(older_store, backup, force=True)

    store = open_store(location=older_store)
    with store.connect() as connection:
        assert not sa.inspect(connection).has_table("from_the_future", schema=store.schema)


def test_without_force_it_is_left_alone(older_store: StoreLocation, tmp_path: Path) -> None:
    backup = tmp_path / "before"
    backup_store(open_store(location=older_store), backup)
    close_stores()
    _upgraded_by_a_newer_version(older_store)

    with pytest.raises(BackupError, match="--force"):
        restore_store(older_store, backup)


def test_the_command_line_names_the_copy_made_before(tmp_path: Path, monkeypatch) -> None:
    location = StoreLocation(url=f"sqlite:///{tmp_path / 'store.db'}")
    monkeypatch.setenv("IMMICH_MEMORIES_DATABASE_URL", location.url)
    copy = tmp_path / "backups" / "before-upgrade-20270101T000000Z.db"
    backup_store(open_store(location=location), copy)
    close_stores()
    _upgraded_by_a_newer_version(location)
    later = tmp_path / "backups" / "before-upgrade-20270201T000000Z.db"
    newer = unmigrated_store(location)
    backup_store(newer, later)
    newer.engine.dispose()

    result = CliRunner().invoke(main, ["runs", "list"])

    said = "".join(result.output.split())
    assert result.exit_code == 1
    assert "Traceback" not in result.output
    assert str(copy) in said
    # A copy of the newer database is no way back.
    assert later.name not in said
