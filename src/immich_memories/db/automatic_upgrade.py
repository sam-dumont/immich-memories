"""What happens before the app upgrades a store that already holds something.

An unreleased build (a checkout, a branch image) stops: its revisions may never reach a
release, and the released app refuses a store that carries them. A release copies the store
first and goes on, also when it can't make the copy. A candidate or a nightly of a PostgreSQL store
stops there: going back is what the copy is for.
"""

from __future__ import annotations

import logging
import shutil
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from packaging.version import InvalidVersion, Version
from sqlalchemy.exc import SQLAlchemyError

from immich_memories._version import __version__

if TYPE_CHECKING:
    from immich_memories.db.store import Store

logger = logging.getLogger(__name__)

BACKUP_PREFIX = "before-upgrade-"
BACKUPS_KEPT = 2


class StoreUpgradeHeld(RuntimeError):
    """The store needs an upgrade that is not made by itself, and it was left as it is."""


def hold_or_back_up(store: Store) -> None:
    """Copy the store, and refuse an unreleased build, or a candidate's without a PostgreSQL copy."""
    # Only builds from a tag or the nightly job have a version without a local part (`+g...`).
    if "+" in __version__:
        raise StoreUpgradeHeld(
            f"This is an unreleased build ({__version__}), and a released version may not open "
            "the store after its upgrade, so the store was left as it is. To upgrade it anyway, "
            "run `immich-memories store migrate`."
        )
    if back_up(store) or store.dialect_name == "sqlite" or _unfinished(__version__) is None:
        return
    raise StoreUpgradeHeld(
        f"{__version__} is a test version, and the copy it makes of the store before upgrading it "
        "failed, so the store was left as it is. `immich-memories store backup` makes a copy and "
        "says what is wrong if it can't. Once you have one, run `immich-memories store migrate` "
        "to upgrade."
    )


def back_up(store: Store) -> bool:
    """Copy the store before an upgrade; whether that worked. A copy that fails warns."""
    from immich_memories.db.backup import BackupError

    try:
        copy = _copy(store)
    except (BackupError, OSError, SQLAlchemyError, sqlite3.Error) as error:
        logger.warning("The store is without a backup for this upgrade: %s", error)
        return False
    logger.info("Backed up the store to %s before upgrading it", copy)
    return True


def _copy(store: Store) -> Path:
    from immich_memories.db.backup import backup_store

    path = store.location.sqlite_path
    if path is None:
        folder, suffix = Path.home() / ".immich-memories" / "backups", ".dump"
    else:
        folder, suffix = path.parent / "backups", ".db"
        _refuse_a_full_disk(path)
    destination = folder / f"{BACKUP_PREFIX}{datetime.now(UTC):%Y%m%dT%H%M%SZ}{suffix}"
    backup_store(store, destination)
    _remove_older(folder, suffix)
    return destination


def _refuse_a_full_disk(path: Path) -> None:
    from immich_memories.db.backup import BackupError

    files = (path, path.with_name(path.name + "-wal"))
    needed = sum(file.stat().st_size for file in files if file.exists())
    free = shutil.disk_usage(path.parent).free
    if free < needed:
        raise BackupError(f"it needs {needed >> 20} MiB and {free >> 20} MiB is free")


def _remove_older(folder: Path, suffix: str) -> None:
    from immich_memories.db.backup import manifest_path

    copies = sorted(folder.glob(f"{BACKUP_PREFIX}*{suffix}"))
    kept = {*copies[-BACKUPS_KEPT:], *_ways_back(copies)}
    for old in copies:
        if old not in kept:
            old.unlink()
            manifest_path(old).unlink(missing_ok=True)


def _ways_back(copies: list[Path]) -> set[Path]:
    """The copies that lead back to the last final release, until the next one is out.

    Candidates and nightlies of one version can upgrade the store many times. The way back is
    the store as the first of them found it: the newest copy that still holds that.
    """
    from immich_memories.db.backup import BackupError, read_manifest

    if _unfinished(__version__) is None:
        return set()
    ways_back: dict[int, Path] = {}
    version, found, start = None, None, 0
    for number, copy in enumerate(copies):
        try:
            manifest = read_manifest(copy)
        except BackupError:
            continue
        maker = _unfinished(manifest.app_version)
        if maker != version:
            version, found, start = maker, manifest.revisions, number
        if maker is None:
            ways_back.clear()
        elif manifest.revisions == found:
            ways_back[start] = copy
    return set(ways_back.values())


def _unfinished(version: str) -> str | None:
    """The version a candidate, a nightly or a build from a checkout leads to; None for a final."""
    try:
        parsed = Version(version)
    except InvalidVersion:
        return None
    return parsed.base_version if parsed.is_prerelease or parsed.local else None
