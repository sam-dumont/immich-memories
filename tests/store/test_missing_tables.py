"""A store that says it is up to date and lacks tables is told of, before a film loses something."""

from __future__ import annotations

import logging

import pytest
import sqlalchemy as sa
from click.testing import CliRunner

from immich_memories.cli import main
from immich_memories.config.loader import Config
from immich_memories.db import close_stores, open_store
from immich_memories.db.inventory import recorded_revisions
from immich_memories.preflight import CheckStatus
from immich_memories.preflight_store import check_store_tables

_GONE = "track_lines"


@pytest.fixture(autouse=True)
def configured(location, monkeypatch):
    """This store is the one the app's settings point at."""
    monkeypatch.setenv("IMMICH_MEMORIES_DATABASE_URL", location.url)
    monkeypatch.setenv("IMMICH_MEMORIES_DATABASE_SCHEMA", location.schema)


def _drop(store, *names: str) -> None:
    with store.begin() as connection:
        for name in names:
            sa.Table(name, sa.MetaData(schema=store.schema)).drop(connection)
    close_stores()


def test_a_missing_table_is_said_in_the_log_in_preflight_and_in_store_status(
    store, location, caplog
):
    _drop(store, _GONE)

    with caplog.at_level(logging.WARNING, logger="immich_memories"):
        opened = open_store(location=location)
        open_store(location=location)

    [said] = [row.getMessage() for row in caplog.records if _GONE in row.getMessage()]
    result = check_store_tables(Config())
    printed = " ".join(CliRunner().invoke(main, ["store", "status"]).output.split())
    assert result.status is CheckStatus.ERROR
    for text in (said, f"{result.message} {result.details}", printed):
        assert _GONE in text
        assert "store restore" in text
    # Told, never repaired.
    with opened.connect() as connection:
        assert not sa.inspect(connection).has_table(_GONE, schema=opened.schema)


def test_a_whole_store_says_nothing(store, location, caplog):
    close_stores()

    with caplog.at_level(logging.WARNING, logger="immich_memories"):
        open_store(location=location)

    assert not caplog.records
    assert check_store_tables(Config()).status is CheckStatus.OK
    assert "Missing" not in CliRunner().invoke(main, ["store", "status"]).output


def test_a_store_from_before_an_upgrade_is_not_called_broken(store):
    """Its newer tables come with the upgrade."""
    version = sa.table("alembic_version", sa.column("version_num"), schema=store.schema)
    with store.begin() as connection:
        assert recorded_revisions(connection, store.schema)
        connection.execute(sa.update(version).values(version_num="0001_foundation"))
    _drop(store, _GONE)

    assert check_store_tables(Config()).status is CheckStatus.OK


def test_a_store_that_does_not_exist_yet_is_not_made_by_the_check(location):
    assert check_store_tables(Config()).status is CheckStatus.OK
    path = location.sqlite_path
    assert path is None or not path.exists()
