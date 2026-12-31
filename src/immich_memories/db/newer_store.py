"""A store a newer version upgraded: used as it is when that version says so, else refused.

The newer version keeps, in the store, the oldest revision whose readers and writers can still use
it (`compatibility_table`). A version that knows that revision opens the store without migrating it
and leaves alone the tables it doesn't know, so going back and forth loses nothing.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import sqlalchemy as sa

if TYPE_CHECKING:
    from immich_memories.db.store import Store

COMPATIBILITY_TABLE = "store_compatibility"


class StoreFromNewerVersion(RuntimeError):
    """The store holds revisions only a newer version knows. It was left as it is."""


def is_newer(revisions: tuple[str, ...]) -> bool:
    """Whether a store at `revisions` was upgraded past everything this version knows."""
    from immich_memories.db.migrate import known_revisions

    return bool(set(revisions) - known_revisions())


def compatibility_table(schema: str | None) -> sa.Table:
    """One row: the oldest revision a version can have and still use this store.

    It belongs to the migrations, as Alembic's own table does, and not to the store's contents:
    a store that holds only this is empty, and no copy carries it to another store.
    """
    return sa.Table(
        COMPATIBILITY_TABLE,
        sa.MetaData(schema=schema),
        sa.Column("oldest_revision", sa.String(), nullable=False),
    )


def usable_as_it_is(store: Store) -> bool:
    """Whether the newer version that upgraded `store` left it fit for this one."""
    from immich_memories.db.migrate import known_revisions

    table = compatibility_table(store.schema)
    with store.connect() as connection:
        if not sa.inspect(connection).has_table(table.name, schema=table.schema):
            return False
        oldest = connection.execute(sa.select(table.c.oldest_revision)).scalars().all()
    return bool(oldest) and set(oldest) <= known_revisions()


def refuse_newer(store: Store, revisions: tuple[str, ...]) -> None:
    """Raise `StoreFromNewerVersion`, naming the way back, when this version can't use `store`."""
    from immich_memories import __version__

    if not is_newer(revisions) or usable_as_it_is(store):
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
