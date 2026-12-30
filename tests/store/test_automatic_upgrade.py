"""Opening an older store: a release backs it up and upgrades it, an unreleased build leaves it."""

from __future__ import annotations

import logging
import os
import pwd
import shutil
from collections import namedtuple
from collections.abc import Callable
from datetime import datetime, timedelta
from itertools import count
from pathlib import Path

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
from immich_memories.db.backup import (
    BackupError,
    backup_store,
    manifest_path,
    read_manifest,
    restore_store,
)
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
    # What a backup's manifest says made it.
    monkeypatch.setattr("immich_memories.__version__", version)


def _older(location: StoreLocation) -> None:
    downgrade(open_store(location=location), LAST_RELEASE)
    close_stores()


def _revisions(location: StoreLocation) -> tuple[str, ...]:
    store = unmigrated_store(location)
    try:
        return current_revisions(store)
    finally:
        store.engine.dispose()


def _copies(folder: Path) -> list[tuple[str, str]]:
    """The copies made before an upgrade, oldest first: which version made it, what it holds."""
    manifests = [read_manifest(file) for file in sorted(folder.glob("before-upgrade-*[pb]"))]
    return [(made.app_version, made.revisions[0]) for made in manifests]


@pytest.fixture
def upgrades(tmp_path, monkeypatch) -> Callable[..., Path]:
    """Open a SQLite store with one version after another, each a minute later than the last.

    Each step is (version, the revision the store is at before it opens it).
    """
    location = StoreLocation(url=f"sqlite:///{tmp_path / 'store.db'}")
    clock = count()

    # WHY: a copy is named after the second it was made in, and these are made within one.
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2027, 1, 1, tzinfo=tz) + timedelta(minutes=next(clock))

    monkeypatch.setattr("immich_memories.db.automatic_upgrade.datetime", Clock)

    def run(*steps: tuple[str, str]) -> Path:
        for version, revision in steps:
            downgrade(open_store(location=location, on_purpose=True), revision)
            close_stores()
            _version(monkeypatch, version)
            open_store(location=location)
            close_stores()
        return tmp_path / "backups"

    return run


BEFORE_BETA = LAST_RELEASE
_TRACKS, _HEADS, _BODIES = "0022_tracks", "0023_photo_heads", "0024_person_bodies"
_CANDIDATES = [
    ("1.3.0rc1", BEFORE_BETA),
    ("1.3.0rc2", _TRACKS),
    ("1.3.0rc3", _HEADS),
    ("1.3.0rc4", _BODIES),
]


def test_the_copy_from_before_a_candidate_stays_through_all_its_candidates(upgrades):
    folder = upgrades(*_CANDIDATES)

    assert _copies(folder) == [_CANDIDATES[0], _CANDIDATES[2], _CANDIDATES[3]]
    assert len(list(folder.iterdir())) == 6, "a removed copy takes its manifest along"


def test_the_final_goes_back_to_two_copies(upgrades):
    folder = upgrades(*_CANDIDATES, ("1.3.0", _BODIES))

    assert _copies(folder) == [_CANDIDATES[3], ("1.3.0", _BODIES)]


def test_after_going_back_the_newer_copy_of_the_old_store_is_the_one_that_stays(upgrades):
    again = ("1.3.0rc2", BEFORE_BETA)

    folder = upgrades(_CANDIDATES[0], again, _CANDIDATES[2], _CANDIDATES[3], ("1.3.0rc5", _BODIES))

    assert _copies(folder) == [again, _CANDIDATES[3], ("1.3.0rc5", _BODIES)]


def test_nightlies_keep_the_copy_from_before_the_first(upgrades):
    nightly = [nightly_version(["v1.2.0"], f"2027010{day}") for day in (1, 2, 3, 4)]
    steps = list(zip(nightly, (BEFORE_BETA, _TRACKS, _HEADS, _BODIES), strict=True))

    assert _copies(upgrades(*steps)) == [steps[0], steps[2], steps[3]]


def test_the_next_minor_gets_a_copy_of_its_own_to_keep(upgrades):
    following = [("1.4.0rc1", _TRACKS), ("1.4.0rc2", _HEADS), ("1.4.0rc3", _BODIES)]

    folder = upgrades(*_CANDIDATES[:2], ("1.3.0", _TRACKS), *following, ("1.4.0rc4", _BODIES))

    assert _copies(folder)[0] == following[0]
    assert len(_copies(folder)) == 3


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


@pytest.fixture
def postgresql(location, monkeypatch) -> StoreLocation:
    """A PostgreSQL store of the last release, about to be opened by a candidate."""
    if location.dialect_name != "postgresql":
        pytest.skip("SQLite is covered above")
    _older(location)
    _version(monkeypatch, "1.3.0rc1")
    return location


def _home_backups() -> Path:
    return Path.home() / ".immich-memories" / "backups"


@pytest.fixture(autouse=True)
def _no_copies_of_another_test():
    assert os.environ["HOME"] != pwd.getpwuid(os.getuid()).pw_dir, "the suite seals HOME"
    shutil.rmtree(_home_backups(), ignore_errors=True)


def test_a_postgresql_store_is_copied_before_it_is_upgraded_and_goes_back(postgresql):
    assert open_store(location=postgresql).applied
    close_stores()

    (copy,) = _home_backups().glob("before-upgrade-*.dump")
    assert read_manifest(copy).revisions == [LAST_RELEASE]
    restore_store(postgresql, copy, force=True)
    assert _revisions(postgresql) == heads()


def test_a_candidate_leaves_a_postgresql_store_it_cannot_copy(postgresql, monkeypatch):
    # WHY: a machine without the PostgreSQL client tools.
    monkeypatch.setattr("immich_memories.db.backup.shutil.which", lambda _name: None)

    with pytest.raises(StoreUpgradeHeld, match="immich-memories store backup"):
        open_store(location=postgresql)
    assert _revisions(postgresql) == (LAST_RELEASE,)

    assert open_store(location=postgresql, on_purpose=True).applied


def test_a_final_upgrades_a_postgresql_store_it_cannot_copy_and_says_so(
    postgresql, monkeypatch, caplog
):
    _version(monkeypatch, "1.3.0")
    # WHY: a machine without the PostgreSQL client tools.
    monkeypatch.setattr("immich_memories.db.backup.shutil.which", lambda _name: None)

    with caplog.at_level(logging.WARNING):
        assert open_store(location=postgresql).applied

    assert "without a backup for this upgrade: pg_dump was not found" in caplog.text


def test_a_server_newer_than_pg_dump_is_named(postgresql, monkeypatch, tmp_path):
    old = tmp_path / "pg_dump"
    old.write_text("#!/bin/sh\necho 'pg_dump (PostgreSQL) 9.6 (Debian 9.6-1)'\n")
    old.chmod(0o755)
    # WHY: the server the suite gets is not newer than its own pg_dump.
    monkeypatch.setattr("immich_memories.db.backup.shutil.which", lambda _name: str(old))

    with pytest.raises(
        BackupError, match=r"is PostgreSQL \d+ and pg_dump is 9.*postgresql-client-\d+"
    ):
        backup_store(unmigrated_store(postgresql), tmp_path / "store.dump")


def test_a_dump_that_fails_leaves_no_half_file(postgresql, monkeypatch, tmp_path):
    broken = tmp_path / "pg_dump"
    broken.write_text(
        '#!/bin/sh\nfor a; do case "$a" in --file=*) echo x > "${a#--file=}";; esac; done\nexit 1\n'
    )
    broken.chmod(0o755)
    # WHY: a dump that stops halfway, as on a full disk.
    monkeypatch.setattr("immich_memories.db.backup.shutil.which", lambda _name: str(broken))

    with pytest.raises(StoreUpgradeHeld):
        open_store(location=postgresql)

    assert not list(_home_backups().glob("*"))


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
