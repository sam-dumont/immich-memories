"""Opening an older store: a release backs it up and upgrades it, an unreleased build leaves it."""

from __future__ import annotations

import logging
from collections import namedtuple

import pytest
import sqlalchemy as sa
from click.testing import CliRunner
from scripts.nightly import nightly_version

from immich_memories.cli import main
from immich_memories.db import (
    StoreLocation,
    close_stores,
    current_revisions,
    downgrade,
    heads,
    open_store,
)
from immich_memories.db.automatic_upgrade import StoreUpgradeHeld
from immich_memories.db.backup import manifest_path, read_manifest
from immich_memories.db.store import unmigrated_store
from immich_memories.db.tables import metadata

LAST_RELEASE = "0020_run_shot_times"
# What a published build carries: a final, a candidate, and the two names `scripts/nightly.py`
# gives a nightly, after a final and after a candidate.
RELEASED = [
    "1.3.0",
    "1.3.0rc1",
    nightly_version(["v1.3.0"], "20270102"),
    nightly_version(["v1.3.0-rc.1"], "20270102"),
]
UNRELEASED = ["1.3.0rc2.dev4+gabc1234", "0+gabc1234", "1.3.0+d20260101"]


def _version(monkeypatch, version: str) -> None:
    monkeypatch.setattr("immich_memories.db.automatic_upgrade.__version__", version)


def _older(location: StoreLocation) -> None:
    downgrade(open_store(location=location), LAST_RELEASE)
    close_stores()


def _revisions(location: StoreLocation) -> tuple[str, ...]:
    store = unmigrated_store(location)
    try:
        return current_revisions(store)
    finally:
        store.engine.dispose()


def _backups(tmp_path) -> list:
    return sorted((tmp_path / "backups").glob("*.db"))


@pytest.mark.parametrize("version", UNRELEASED)
def test_an_unreleased_build_leaves_an_older_store_at_its_revision(location, monkeypatch, version):
    _older(location)
    _version(monkeypatch, version)

    with pytest.raises(StoreUpgradeHeld, match="immich-memories store migrate"):
        open_store(location=location)

    assert _revisions(location) == (LAST_RELEASE,)


def test_an_unreleased_build_creates_a_new_store_and_opens_a_current_one(location, monkeypatch):
    _version(monkeypatch, UNRELEASED[0])
    open_store(location=location)
    close_stores()

    assert open_store(location=location).applied == ()
    assert _revisions(location) == heads()


@pytest.mark.parametrize("version", RELEASED)
def test_a_release_a_candidate_and_a_nightly_upgrade_by_themselves(location, monkeypatch, version):
    _older(location)
    _version(monkeypatch, version)

    assert open_store(location=location).applied

    assert _revisions(location) == heads()


@pytest.mark.parametrize("command", [["runs", "list"], ["auto", "status"], ["ui"]])
def test_a_command_of_an_unreleased_build_stops_with_the_reason(tmp_path, monkeypatch, command):
    location = StoreLocation(url=f"sqlite:///{tmp_path / 'store.db'}")
    monkeypatch.setenv("IMMICH_MEMORIES_DATABASE_URL", location.url)
    _older(location)
    _version(monkeypatch, UNRELEASED[0])

    result = CliRunner().invoke(main, ["--config", str(tmp_path / "config.yaml"), *command])

    assert result.exit_code == 1
    assert isinstance(result.exception, SystemExit)
    assert "unreleased build" in result.output
    assert _revisions(location) == (LAST_RELEASE,)


def test_store_migrate_of_an_unreleased_build_upgrades_on_purpose(tmp_path, monkeypatch):
    location = StoreLocation(url=f"sqlite:///{tmp_path / 'store.db'}")
    monkeypatch.setenv("IMMICH_MEMORIES_DATABASE_URL", location.url)
    _older(location)
    _version(monkeypatch, UNRELEASED[0])

    result = CliRunner().invoke(main, ["store", "migrate"])

    assert result.exit_code == 0, result.output
    assert _revisions(location) == heads()


@pytest.mark.parametrize("version", RELEASED)
def test_the_sqlite_store_is_copied_before_it_is_upgraded(tmp_path, monkeypatch, version):
    location = StoreLocation(url=f"sqlite:///{tmp_path / 'store.db'}")
    _older(location)
    _version(monkeypatch, version)

    open_store(location=location)

    (backup,) = _backups(tmp_path)
    assert _revisions(StoreLocation(url=f"sqlite:///{backup}")) == (LAST_RELEASE,)
    assert read_manifest(backup).revisions == [LAST_RELEASE]


def test_a_new_store_and_a_current_one_get_no_copy(tmp_path):
    location = StoreLocation(url=f"sqlite:///{tmp_path / 'store.db'}")
    open_store(location=location)
    close_stores()
    open_store(location=location)

    assert not (tmp_path / "backups").exists()


def test_the_last_two_copies_stay_and_a_backup_made_by_hand_is_never_removed(tmp_path, monkeypatch):
    location = StoreLocation(url=f"sqlite:///{tmp_path / 'store.db'}")
    _older(location)
    _version(monkeypatch, "1.3.0")
    folder = tmp_path / "backups"
    folder.mkdir()
    old = [folder / f"before-upgrade-2020010{day}T000000Z.db" for day in (1, 2, 3)]
    by_hand = folder / "store-20200101T000000Z.db"
    for path in (*old, by_hand):
        path.write_bytes(b"")
        manifest_path(path).write_text("{}")

    open_store(location=location)

    kept = _backups(tmp_path)
    assert by_hand in kept
    assert manifest_path(by_hand).exists()
    copies = [path for path in kept if path != by_hand]
    assert len(copies) == 2
    assert copies[0] == old[2]
    assert not any(manifest_path(path).exists() for path in old[:2])


def test_a_full_disk_skips_the_copy_with_a_warning_and_still_upgrades(
    tmp_path, monkeypatch, caplog
):
    location = StoreLocation(url=f"sqlite:///{tmp_path / 'store.db'}")
    _older(location)
    _version(monkeypatch, "1.3.0")
    usage = namedtuple("usage", "total used free")
    # WHY: a test cannot fill the disk it runs on.
    monkeypatch.setattr("shutil.disk_usage", lambda _path: usage(100, 100, 0))

    with caplog.at_level(logging.WARNING):
        open_store(location=location)

    assert "without a backup" in caplog.text
    assert _backups(tmp_path) == []
    assert _revisions(location) == heads()


def test_a_copy_that_fails_warns_and_still_upgrades(tmp_path, monkeypatch, caplog):
    location = StoreLocation(url=f"sqlite:///{tmp_path / 'store.db'}")
    _older(location)
    _version(monkeypatch, "1.3.0")
    (tmp_path / "backups").write_text("a file where the folder belongs")

    with caplog.at_level(logging.WARNING):
        open_store(location=location)

    assert "without a backup" in caplog.text
    assert _revisions(location) == heads()


def test_postgresql_points_to_the_backup_command(location, monkeypatch, caplog):
    if location.dialect_name != "postgresql":
        pytest.skip("SQLite makes the copy itself")
    _older(location)
    _version(monkeypatch, "1.3.0")

    with caplog.at_level(logging.INFO):
        open_store(location=location)

    assert "immich-memories store backup" in caplog.text


def _rows(store) -> dict[str, tuple[tuple[str, ...], list[str]]]:
    """Every table in the store as (columns, rows), read as the database has them."""
    with store.connect() as connection:
        inspector = sa.inspect(connection)
        return {
            name: _select(
                connection,
                store,
                name,
                tuple(column["name"] for column in inspector.get_columns(name, store.schema)),
            )
            for name in inspector.get_table_names(store.schema)
            if name != "alembic_version"
        }


def _select(connection, store, name: str, columns: tuple[str, ...]):
    table = sa.table(name, *map(sa.column, columns), schema=store.schema)
    return columns, sorted(repr(tuple(row)) for row in connection.execute(sa.select(table)))


def test_a_filled_store_of_the_last_release_keeps_every_row(store, location, tmp_path, monkeypatch):
    from immich_memories.config.loader import Config, set_config

    from .legacy_home import fill_every_table, write_legacy_home

    config = Config()
    config.cache.database = "~/.immich-memories/cache.db"
    config.cache.directory = "~/.immich-memories/cache"
    set_config(config)
    try:
        fill_every_table(store, write_legacy_home(tmp_path / "home"))
    finally:
        set_config(None)
    downgrade(store, LAST_RELEASE)
    before = _rows(store)
    assert all(rows for _, rows in before.values())
    close_stores()
    _version(monkeypatch, "1.3.0")

    upgraded = open_store(location=location)

    with upgraded.connect() as connection:
        after = {
            name: _select(connection, upgraded, name, columns)
            for name, (columns, _) in before.items()
        }
    assert after == before
    assert {table.name for table in metadata.sorted_tables} <= set(_rows(upgraded))
    assert _revisions(location) == heads()
