"""track_folders, tracks, track_files, track_recordings, track_lines: the recordings of the folders

Revision ID: 0022_tracks
Revises: 0021_findings
Create Date: 2026-12-27
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from immich_memories.db.migrate import migration_schema

revision: str = "0022_tracks"
down_revision: str | Sequence[str] | None = "0021_findings"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _references(schema: str | None, table: str, column: str) -> list[str]:
    return [f"{schema}.{table}.{column}" if schema else f"{table}.{column}"]


def _number(name: str, *, unknown: bool = False) -> sa.Column:
    return sa.Column(name, sa.Float(), nullable=unknown)


def upgrade() -> None:
    schema = migration_schema()
    op.create_table(
        "track_folders",
        sa.Column("path", sa.String(), nullable=False),
        sa.Column("state", sa.String(), nullable=False),
        sa.Column("ignored", sa.Integer(), nullable=False),
        _number("looked_at"),
        sa.PrimaryKeyConstraint("path", name=op.f("pk_track_folders")),
        schema=schema,
    )
    op.create_table(
        "tracks",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("kind", sa.String(), nullable=True),
        sa.Column("problem", sa.String(), nullable=True),
        sa.Column("reader", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tracks")),
        schema=schema,
    )
    op.create_table(
        "track_files",
        sa.Column("folder", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("size", sa.BigInteger(), nullable=False),
        sa.Column("modified_ns", sa.BigInteger(), nullable=False),
        _number("noticed_at"),
        sa.Column("track_id", sa.String(), nullable=True),
        sa.Column("no_access", sa.Boolean(), nullable=False),
        sa.Column("away", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(
            ["folder"],
            _references(schema, "track_folders", "path"),
            name=op.f("fk_track_files_folder_track_folders"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["track_id"],
            _references(schema, "tracks", "id"),
            name=op.f("fk_track_files_track_id_tracks"),
        ),
        sa.PrimaryKeyConstraint("folder", "name", name=op.f("pk_track_files")),
        schema=schema,
    )
    op.create_index(
        op.f("ix_track_files_track_id"), "track_files", ["track_id"], unique=False, schema=schema
    )
    op.create_table(
        "track_recordings",
        sa.Column("track_id", sa.String(), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        _number("started"),
        _number("ended"),
        sa.Column("sport", sa.String(), nullable=False),
        sa.Column("detail", sa.String(), nullable=False),
        _number("metres"),
        sa.Column("length_by", sa.String(), nullable=False),
        _number("climb", unknown=True),
        _number("timer", unknown=True),
        _number("origin_lat"),
        _number("origin_lon"),
        _number("finish_lat"),
        _number("finish_lon"),
        _number("farthest_lat"),
        _number("farthest_lon"),
        _number("south"),
        _number("west"),
        _number("north"),
        _number("east"),
        sa.ForeignKeyConstraint(
            ["track_id"],
            _references(schema, "tracks", "id"),
            name=op.f("fk_track_recordings_track_id_tracks"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("track_id", "number", name=op.f("pk_track_recordings")),
        schema=schema,
    )
    op.create_index(
        op.f("ix_track_recordings_started"),
        "track_recordings",
        ["started"],
        unique=False,
        schema=schema,
    )
    op.create_table(
        "track_lines",
        sa.Column("track_id", sa.String(), nullable=False),
        sa.Column("lines", sa.LargeBinary(), nullable=False),
        sa.ForeignKeyConstraint(
            ["track_id"],
            _references(schema, "tracks", "id"),
            name=op.f("fk_track_lines_track_id_tracks"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("track_id", name=op.f("pk_track_lines")),
        schema=schema,
    )


def downgrade() -> None:
    schema = migration_schema()
    for table in ("track_lines", "track_recordings", "track_files", "tracks", "track_folders"):
        op.drop_table(table, schema=schema)
