"""A store a newer version upgraded: this version can't use it, and says how to get back."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from immich_memories.db.store import Store


class StoreFromNewerVersion(RuntimeError):
    """The store holds revisions only a newer version knows. It was left as it is."""


def is_newer(revisions: tuple[str, ...]) -> bool:
    """Whether a store at `revisions` was upgraded past everything this version knows."""
    from immich_memories.db.migrate import known_revisions

    return bool(set(revisions) - known_revisions())


def refuse_newer(store: Store, revisions: tuple[str, ...]) -> None:
    """Raise `StoreFromNewerVersion`, naming the way back, when this version can't use `store`."""
    from immich_memories import __version__

    if not is_newer(revisions):
        return
    backup = _last_usable_backup(store)
    raise StoreFromNewerVersion(
        f"The store at {store.location} was upgraded by a newer version of Immich Memories, and "
        f"{__version__} can't use it. Nothing was changed. Go back to the newer version, or stop "
        "the app and put back a backup from before the upgrade: "
        f"`immich-memories store restore --from {backup or 'BACKUP'} --force`. What the app "
        "recorded after that backup is lost; films already made stay."
    )


def _last_usable_backup(store: Store) -> Path | None:
    """The newest backup in the usual folders that this version can restore."""
    from immich_memories.db.backup import BackupError, read_manifest

    found = []
    for file in _backups(store):
        try:
            manifest = read_manifest(file)
        except BackupError:
            continue
        if manifest.backend == store.dialect_name and not is_newer(tuple(manifest.revisions)):
            found.append((manifest.created_at, file))
    return max(found)[1] if found else None


def _backups(store: Store) -> Iterator[Path]:
    path = store.location.sqlite_path
    folders = {Path.home() / ".immich-memories" / "backups"}
    if path is not None:
        folders.add(path.parent / "backups")
    for folder in folders:
        yield from (file for file in folder.glob("*") if file.suffix in (".db", ".dump"))
