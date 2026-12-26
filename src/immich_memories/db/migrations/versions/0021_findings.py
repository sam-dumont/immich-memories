"""findings, finding_pictures, search_limits: what pictures were recognised to show, kept once

Revision ID: 0021_findings
Revises: 0020_run_shot_times
Create Date: 2026-12-26
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from immich_memories.db.migrate import migration_schema

revision: str = "0021_findings"
down_revision: str | Sequence[str] | None = "0020_run_shot_times"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    schema = migration_schema()
    op.create_table(
        "findings",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("source", sa.String(), nullable=True),
        sa.Column("choices", sa.JSON(), nullable=False),
        sa.Column("page", sa.String(), nullable=True),
        sa.Column("provider", sa.String(), nullable=True),
        sa.Column("searched_at", sa.DateTime(), nullable=True),
        sa.Column("searches", sa.Integer(), nullable=False),
        sa.Column("asked_about", sa.JSON(), nullable=False),
        sa.Column("starts_at", sa.DateTime(), nullable=True),
        sa.Column("ends_at", sa.DateTime(), nullable=True),
        sa.Column("latitude", sa.Float(), nullable=True),
        sa.Column("longitude", sa.Float(), nullable=True),
        sa.Column("found_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_findings")),
        schema=schema,
    )
    op.create_index(
        op.f("ix_findings_kind_starts_at"),
        "findings",
        ["kind", "starts_at"],
        unique=False,
        schema=schema,
    )
    op.create_table(
        "finding_pictures",
        sa.Column("finding_id", sa.String(), nullable=False),
        sa.Column("asset_id", sa.String(), nullable=False),
        sa.Column("removed", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(
            ["finding_id"],
            [f"{schema}.findings.id" if schema else "findings.id"],
            name=op.f("fk_finding_pictures_finding_id_findings"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("finding_id", "asset_id", name=op.f("pk_finding_pictures")),
        schema=schema,
    )
    op.create_index(
        op.f("ix_finding_pictures_asset_id"),
        "finding_pictures",
        ["asset_id"],
        unique=False,
        schema=schema,
    )
    op.create_table(
        "search_limits",
        sa.Column("provider", sa.String(), nullable=False),
        sa.Column("paused_until", sa.DateTime(), nullable=True),
        sa.Column("day", sa.String(), nullable=False),
        sa.Column("asked", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("provider", name=op.f("pk_search_limits")),
        schema=schema,
    )


def downgrade() -> None:
    schema = migration_schema()
    op.drop_table("search_limits", schema=schema)
    op.drop_table("finding_pictures", schema=schema)
    op.drop_table("findings", schema=schema)
