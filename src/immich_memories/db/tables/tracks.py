"""What is known about the GPX, TCX and FIT files of the folders the app reads.

A file is a place in a folder; a track is its content, once however many files hold it. A file
without a track is still to be read. A track has a row for each recording in it, and one with the
exact lines, apart so that a list never loads them.

Times are epoch seconds, as in the files: recordings are compared with pictures to the second.
"""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Table,
)

from immich_memories.db.metadata import metadata

track_folders = Table(
    "track_folders",
    metadata,
    Column("path", String(), primary_key=True),
    # What the last look found: see `FolderState`.
    Column("state", String(), nullable=False),
    # Files past the limit, which have no row.
    Column("ignored", Integer, nullable=False),
    Column("looked_at", Float(), nullable=False),
)

tracks = Table(
    "tracks",
    metadata,
    # The digest of the content.
    Column("id", String(), primary_key=True),
    # None when the content gives no route; `problem` says why.
    Column("kind", String(), nullable=True),
    Column("problem", String(), nullable=True),
    # Which version of the reader said so.
    Column("reader", Integer, nullable=False),
)

track_files = Table(
    "track_files",
    metadata,
    Column(
        "folder",
        String(),
        ForeignKey(track_folders.c.path, ondelete="CASCADE"),
        primary_key=True,
    ),
    # Relative to the folder.
    Column("name", String(), primary_key=True),
    Column("size", BigInteger, nullable=False),
    Column("modified_ns", BigInteger, nullable=False),
    # When this size and time were first seen: a file still being copied is left alone.
    Column("noticed_at", Float(), nullable=False),
    # None: not read yet.
    Column("track_id", String(), ForeignKey(tracks.c.id), nullable=True),
    # The file itself can't be opened.
    Column("no_access", Boolean, nullable=False),
    # The folder, or the one inside it that holds the file, was not there at the last look.
    Column("away", Boolean, nullable=False),
)
Index("ix_track_files_track_id", track_files.c.track_id)

track_recordings = Table(
    "track_recordings",
    metadata,
    Column("track_id", String(), ForeignKey(tracks.c.id, ondelete="CASCADE"), primary_key=True),
    Column("number", Integer, primary_key=True),
    Column("started", Float(), nullable=False),
    Column("ended", Float(), nullable=False),
    Column("sport", String(), nullable=False),
    Column("detail", String(), nullable=False),
    Column("metres", Float(), nullable=False),
    # Who says how long it is; "doubtful" when nobody can.
    Column("length_by", String(), nullable=False),
    # None: neither the device nor its altitudes can say.
    Column("climb", Float(), nullable=True),
    # The seconds the device's timer ran.
    Column("timer", Float(), nullable=True),
    # Rounded to about a hundred metres: the start, the end, the point furthest from the start,
    # and the box around all of it.
    Column("origin_lat", Float(), nullable=False),
    Column("origin_lon", Float(), nullable=False),
    Column("finish_lat", Float(), nullable=False),
    Column("finish_lon", Float(), nullable=False),
    Column("farthest_lat", Float(), nullable=False),
    Column("farthest_lon", Float(), nullable=False),
    Column("south", Float(), nullable=False),
    Column("west", Float(), nullable=False),
    Column("north", Float(), nullable=False),
    Column("east", Float(), nullable=False),
)
Index("ix_track_recordings_started", track_recordings.c.started)

track_lines = Table(
    "track_lines",
    metadata,
    Column("track_id", String(), ForeignKey(tracks.c.id, ondelete="CASCADE"), primary_key=True),
    # Every position and its time, packed (`tracks/kept_lines.py`).
    Column("lines", LargeBinary, nullable=False),
)
