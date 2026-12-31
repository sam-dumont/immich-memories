"""One store, used by this version and the one before it in turn, with nothing lost."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
import sqlalchemy as sa

from immich_memories.config.loader import Config, set_config
from immich_memories.db import Store, StoreLocation, close_stores, migrate, now_db, open_store
from immich_memories.db.inventory import digests
from immich_memories.db.migrate import (
    MIGRATIONS_DIR,
    downgrade,
    heads,
    oldest_compatible_revision,
)
from immich_memories.db.newer_store import (
    StoreFromNewerVersion,
    compatibility_table,
    usable_as_it_is,
)
from immich_memories.db.store import unmigrated_store
from immich_memories.db.tables import findings, settings

from .legacy_home import fill_every_table, write_legacy_home
from .schema_promise import broken_promises, shapes

LAST_OF_1_2 = "0020_run_shot_times"


@pytest.fixture(autouse=True)
def released(monkeypatch) -> None:
    # An unreleased build holds every upgrade; both versions here are published ones.
    monkeypatch.setattr("immich_memories.db.automatic_upgrade.__version__", "1.3.0rc1")


def _promise(store: Store) -> list[str]:
    with store.connect() as connection:
        promise = compatibility_table(store.schema)
        return list(connection.execute(sa.select(promise.c.oldest_revision)).scalars())


def _forget_promise(store: Store) -> None:
    with store.begin() as connection:
        compatibility_table(store.schema).drop(connection)


def _as_1_2_left_it(location: StoreLocation) -> None:
    store = open_store(location=location)
    downgrade(store, LAST_OF_1_2)
    _forget_promise(store)
    close_stores()


@pytest.fixture
def as_the_version_before(monkeypatch, tmp_path: Path):
    """Give this app the history of 1.2: the same files, without the ones added since."""

    # WHY: the packaged history is the boundary between two versions; one checkout has only one.
    def become(older: bool) -> None:
        close_stores()
        history = MIGRATIONS_DIR
        if older:
            history = tmp_path / "history"
            if not history.exists():
                shutil.copytree(MIGRATIONS_DIR, history)
                for file in (history / "versions").glob("00*.py"):
                    if file.stem > LAST_OF_1_2:
                        file.unlink()
        monkeypatch.setattr(migrate, "MIGRATIONS_DIR", history)

    return become


def _save(location: StoreLocation, key: str) -> None:
    with open_store(location=location).begin() as connection:
        connection.execute(
            sa.insert(settings).values(key=key, value="yes", secret=False, updated_at=now_db())
        )


def _saved(location: StoreLocation) -> set[str]:
    with open_store(location=location).connect() as connection:
        return set(connection.execute(sa.select(settings.c.key)).scalars())


def _contents(location: StoreLocation) -> dict[str, tuple[int, str]]:
    with open_store(location=location).connect() as connection:
        return digests(connection)


def _find_something(location: StoreLocation) -> None:
    with open_store(location=location).begin() as connection:
        connection.execute(
            sa.insert(findings).values(
                id="f",
                kind="concert",
                status="found",
                choices=[],
                searches=0,
                asked_about=[],
                found_at=now_db(),
            )
        )


def _fill(location: StoreLocation, home: Path) -> None:
    config = Config()
    config.cache.database = "~/.immich-memories/cache.db"
    config.cache.directory = "~/.immich-memories/cache"
    set_config(config)
    try:
        fill_every_table(open_store(location=location), write_legacy_home(home))
    finally:
        set_config(None)


def test_both_versions_use_the_store_in_turn_and_nothing_is_lost(
    location: StoreLocation, as_the_version_before, tmp_path: Path
) -> None:
    _fill(location, tmp_path / "home")
    first = _contents(location)
    _as_1_2_left_it(location)
    as_the_version_before(True)
    _save(location, "made.in.1_2")

    as_the_version_before(False)
    assert open_store(location=location).applied
    _save(location, "made.in.1_3")
    _find_something(location)
    left = _contents(location)
    since_1_2 = {"findings", "finding_pictures", "photo_eyes", "photo_heads", "person_bodies"}
    since_1_2 |= {name for name in left if name.startswith("track")} | {"search_limits"}
    assert {name for name in left if left[name] != first[name]} <= since_1_2 | {"settings"}

    as_the_version_before(True)
    back = open_store(location=location)
    assert back.applied == ()
    assert _saved(location) >= {"made.in.1_2", "made.in.1_3"}
    assert _contents(location) == left
    _save(location, "made.back.in.1_2")

    as_the_version_before(False)
    again = open_store(location=location)
    assert again.applied == ()
    assert _saved(location) >= {"made.in.1_2", "made.in.1_3", "made.back.in.1_2"}
    now = _contents(location)
    assert {name for name in now if now[name] != left[name]} == {"settings"}
    assert now["findings"][0] == 1


def test_a_store_upgraded_before_the_promise_was_kept_gets_it(location: StoreLocation) -> None:
    _forget_promise(open_store(location=location))
    close_stores()

    store = open_store(location=location)

    assert store.applied == ()
    assert _promise(store) == [LAST_OF_1_2]


def test_an_older_version_past_the_promise_refuses(
    location: StoreLocation, as_the_version_before, monkeypatch
) -> None:
    # A later migration that does more than add raises the promise to itself.
    monkeypatch.setattr(migrate, "_ONLY_ADDITIONS_SINCE", heads()[0])
    open_store(location=location)

    as_the_version_before(True)

    with pytest.raises(StoreFromNewerVersion):
        open_store(location=location)


def test_a_migration_raises_the_promise_by_saying_so(monkeypatch, tmp_path: Path) -> None:
    history = tmp_path / "raised"
    shutil.copytree(MIGRATIONS_DIR, history)
    (history / "versions" / "9998_breaks.py").write_text(
        f'revision = "9998_breaks"\ndown_revision = "{heads()[0]}"\noldest_compatible = revision\n'
    )
    (history / "versions" / "9999_adds.py").write_text(
        'revision = "9999_adds"\ndown_revision = "9998_breaks"\n'
    )
    # WHY: the packaged history is what a release ships; the next one's is not written yet.
    monkeypatch.setattr(migrate, "MIGRATIONS_DIR", history)

    assert oldest_compatible_revision() == "9998_breaks"


def test_migrations_since_the_promise_only_add(location: StoreLocation) -> None:
    """If this fails, 1.2 can't use the store after your migration, and going back is not safe.

    Change the migration so it only adds. If that can't be done, it is for the next line to make:
    put `oldest_compatible = revision` in the migration's file, and older versions refuse the store.
    """
    store = open_store(location=location)
    downgrade(store, oldest_compatible_revision())
    before = shapes(store)
    close_stores()

    assert broken_promises(before, shapes(open_store(location=location))) == []


BREAKING = {
    "a table is gone": "DROP TABLE {s}track_lines",
    "a column was renamed": "ALTER TABLE {s}settings RENAME COLUMN value TO saved",
    "a unique rule": "CREATE UNIQUE INDEX one_a_day ON {s}settings (updated_at)",
    "a child without cascade": (
        "CREATE TABLE {s}child (key VARCHAR PRIMARY KEY REFERENCES {s}settings (key))"
    ),
}


def _broken_by(store: Store, change: str) -> list[str]:
    before = shapes(store)
    prefix = f"{store.schema}." if store.schema else ""
    with store.begin() as connection:
        connection.execute(sa.text(change.format(s=prefix)))
    return broken_promises(before, shapes(store))


@pytest.mark.parametrize("change", BREAKING.values(), ids=BREAKING)
def test_the_guard_sees_what_would_break_an_older_version(store: Store, change: str) -> None:
    assert _broken_by(store, change)


def test_the_guard_allows_a_required_column_with_a_default(store: Store) -> None:
    """An insert of the older version leaves it out, and the database fills it in."""
    column = "ALTER TABLE {s}settings ADD COLUMN extra VARCHAR NOT NULL DEFAULT ''"

    assert _broken_by(store, column) == []


def test_a_store_without_the_promise_is_not_usable(location: StoreLocation) -> None:
    store = unmigrated_store(location)
    assert not usable_as_it_is(store)
    store.engine.dispose()
