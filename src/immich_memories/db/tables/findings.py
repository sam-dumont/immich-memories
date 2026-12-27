"""What the pictures were recognised to show, once, for every film that comes after.

A finding is one thing with a name and the pictures that belong to it. An event is one happening:
it has a start and an end, and a race held every year is a finding for each year. `kind` leaves
room for things with no date, such as a landmark visited many times.

"Nothing found" is a finding with no name, so it is not worked out again. A search that was
refused or never answered is not one. No page text and no other results are kept.
"""

from __future__ import annotations

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Table,
)

from immich_memories.db.metadata import metadata

findings = Table(
    "findings",
    metadata,
    Column("id", String(), primary_key=True),
    Column("kind", String(), nullable=False),
    # None: nothing was found, or the owner said it was no event.
    Column("name", String(), nullable=True),
    # proven, question (only the owner can settle it) or nothing.
    Column("status", String(), nullable=False),
    # signs, search, another_year or owner. Nothing is written over an owner's row.
    Column("source", String(), nullable=True),
    # The names a question offers.
    Column("choices", JSON, nullable=False),
    # The page that proves a searched name, and who was asked, when, how often, about what.
    Column("page", String(), nullable=True),
    Column("provider", String(), nullable=True),
    Column("searched_at", DateTime, nullable=True),
    Column("searches", Integer, nullable=False),
    Column("asked_about", JSON, nullable=False),
    # On the pictures' own clock.
    Column("starts_at", DateTime, nullable=True),
    Column("ends_at", DateTime, nullable=True),
    Column("latitude", Float(), nullable=True),
    Column("longitude", Float(), nullable=True),
    Column("found_at", DateTime, nullable=False),
)
Index("ix_findings_kind_starts_at", findings.c.kind, findings.c.starts_at)

finding_pictures = Table(
    "finding_pictures",
    metadata,
    Column(
        "finding_id",
        String(),
        ForeignKey(findings.c.id, ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("asset_id", String(), primary_key=True),
    # The owner took it out: no later run puts it back.
    Column("removed", Boolean(), nullable=False),
)
Index("ix_finding_pictures_asset_id", finding_pictures.c.asset_id)

search_limits = Table(
    "search_limits",
    metadata,
    Column("provider", String(), primary_key=True),
    # After a refusal nothing is asked before this, whichever process starts next.
    Column("paused_until", DateTime, nullable=True),
    Column("day", String(), nullable=False),
    Column("asked", Integer, nullable=False),
)
