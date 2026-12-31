"""What a migration may do to the tables an older version still reads and writes: only add to them."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import sqlalchemy as sa

from immich_memories.db import Store


@dataclass(frozen=True)
class TableShape:
    """The parts of a table that a reader or a writer of it depends on."""

    columns: dict[str, dict[str, Any]]
    # The primary key, unique rules, checks and foreign keys: each can refuse a row.
    rules: frozenset[str]
    points_at: frozenset[tuple[str, str]] = field(default_factory=frozenset)


def shapes(store: Store) -> dict[str, TableShape]:
    """Every table of the store, as the database describes it."""
    with store.connect() as connection:
        inspector = sa.inspect(connection)
        return {
            name: _shape(inspector, name, store.schema)
            for name in inspector.get_table_names(schema=store.schema)
        }


def _shape(inspector: sa.Inspector, name: str, schema: str | None) -> TableShape:
    keys = inspector.get_foreign_keys(name, schema=schema)
    rules = [
        f"primary key {inspector.get_pk_constraint(name, schema=schema)['constrained_columns']}",
        *(f"unique {u['column_names']}" for u in inspector.get_unique_constraints(name, schema)),
        *(
            f"unique {i['column_names']}"
            for i in inspector.get_indexes(name, schema)
            if i["unique"]
        ),
        *(f"check {c['sqltext']}" for c in inspector.get_check_constraints(name, schema)),
        *(f"foreign key {k['constrained_columns']} to {k['referred_table']}" for k in keys),
    ]
    return TableShape(
        columns={
            column["name"]: {
                "type": str(column["type"]),
                "nullable": column["nullable"],
                "default": column["default"],
            }
            for column in inspector.get_columns(name, schema=schema)
        },
        rules=frozenset(rules),
        points_at=frozenset(
            (k["referred_table"], (k["options"].get("ondelete") or "NO ACTION").upper())
            for k in keys
        ),
    )


def broken_promises(before: dict[str, TableShape], after: dict[str, TableShape]) -> list[str]:
    """What changed that a version knowing only `before` would trip over; empty when nothing."""
    broken = [f"{name}: the table is gone" for name in before if name not in after]
    for name, old in before.items():
        if name in after:
            broken += [f"{name}.{problem}" for problem in _changes(old, after[name])]
    for name in after.keys() - before.keys():
        broken += [
            f"{name}: stops rows of {parent} from being deleted"
            for parent, ondelete in after[name].points_at
            if parent in before and ondelete not in ("CASCADE", "SET NULL")
        ]
    return sorted(broken)


def _changes(old: TableShape, new: TableShape) -> list[str]:
    problems = [
        f"{column}: is gone or was renamed"
        if column not in new.columns
        else f"{column}: changed from {was} to {new.columns[column]}"
        for column, was in old.columns.items()
        if new.columns.get(column) != was
    ]
    problems += [
        f"{column}: is required and has no default"
        for column, now in new.columns.items()
        if column not in old.columns and not now["nullable"] and now["default"] is None
    ]
    return problems + [f"{rule}: added or removed" for rule in old.rules ^ new.rules]
