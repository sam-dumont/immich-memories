"""The copy the app makes of a SQLite store before it upgrades it."""

from __future__ import annotations

import logging
import shutil
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from sqlalchemy.exc import SQLAlchemyError

if TYPE_CHECKING:
    from immich_memories.db.store import Store

logger = logging.getLogger(__name__)

BACKUP_PREFIX = "before-upgrade-"
BACKUPS_KEPT = 2


def back_up(store: Store) -> None:
    """Copy a SQLite store beside itself. A copy that fails warns; the upgrade goes on."""
    from immich_memories.db.backup import BackupError

    if store.dialect_name != "sqlite":
        logger.info(
            "Upgrading the store. PostgreSQL gets no automatic backup; "
            "`immich-memories store backup` makes one"
        )
        return
    path = store.location.sqlite_path
    if path is None:
        return
    try:
        copy = _copy(store, path)
    except (BackupError, OSError, SQLAlchemyError, sqlite3.Error) as error:
        logger.warning("Upgrading the store without a backup: %s", error)
        return
    logger.info("Backed up the store to %s before upgrading it", copy)


def _copy(store: Store, path: Path) -> Path:
    from immich_memories.db.backup import BackupError, backup_store

    folder = path.parent / "backups"
    files = (path, path.with_name(path.name + "-wal"))
    needed = sum(file.stat().st_size for file in files if file.exists())
    free = shutil.disk_usage(path.parent).free
    if free < needed:
        raise BackupError(f"it needs {needed >> 20} MiB and {free >> 20} MiB is free")
    destination = folder / f"{BACKUP_PREFIX}{datetime.now(UTC):%Y%m%dT%H%M%SZ}.db"
    backup_store(store, destination)
    _remove_older(folder)
    return destination


def _remove_older(folder: Path) -> None:
    from immich_memories.db.backup import manifest_path

    for old in sorted(folder.glob(f"{BACKUP_PREFIX}*.db"))[:-BACKUPS_KEPT]:
        old.unlink()
        manifest_path(old).unlink(missing_ok=True)
