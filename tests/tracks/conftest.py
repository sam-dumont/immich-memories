"""Track tests: a store of their own, and no wait before a new file is read."""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest

from immich_memories.db import StoreLocation, close_stores, open_store
from immich_memories.tracks import scanning


@pytest.fixture(scope="session")
def migrated(tmp_path_factory) -> Path:
    """An empty store at head, copied for each test: migrating one takes longer than most tests."""
    path = tmp_path_factory.mktemp("track-store") / "store.db"
    store = open_store(location=StoreLocation(url=f"sqlite:///{path}"))
    with store.connect() as connection:
        connection.exec_driver_sql("PRAGMA wal_checkpoint(TRUNCATE)")
    close_stores()
    return path


@pytest.fixture(autouse=True)
def own_store(migrated: Path, tmp_path_factory, monkeypatch) -> Iterator[None]:
    path = tmp_path_factory.mktemp("store") / "store.db"
    shutil.copy(migrated, path)
    close_stores()
    monkeypatch.setenv("IMMICH_MEMORIES_DATABASE_URL", f"sqlite:///{path}")
    yield
    close_stores()


@pytest.fixture(autouse=True)
def no_wait(monkeypatch) -> None:
    monkeypatch.setattr(scanning, "SETTLE_S", 0.0)
