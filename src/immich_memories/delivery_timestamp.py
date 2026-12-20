"""The date a finished film is filed under, and how that instant is written down.

A film is about a stretch of days: a year, a trip, a day remembered across the
years. By default (`upload.film_date: logical`) both the container tags and the
Immich upload fields carry the last moment of that stretch, so the film sits in
the timeline where what it shows ends, or when it was made if that stretch
has not ended yet; `created` files it when it was made.
"""

from __future__ import annotations

import os
import struct
from collections import Counter
from datetime import UTC, date, datetime, time, timedelta, timezone
from typing import TYPE_CHECKING, BinaryIO

from immich_memories.memory_types.date_builders import on_this_day_anniversary
from immich_memories.memory_types.registry import MemoryType
from immich_memories.timeperiod import same_day_in_year

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator
    from pathlib import Path

    from immich_memories.api.models import Asset

__all__ = [
    "CARRY_CONTAINER_METADATA",
    "DROP_DEMUXED_TAGS",
    "capture_metadata_args",
    "carry_capture_instant",
    "film_capture_instant",
    "film_date",
    "stamp_capture_instant",
]

_QUARTER_HOUR = timedelta(minutes=15)
_LAST_SECOND = time(23, 59, 59)

# What FFmpeg's demuxer reports from an input's movie header and file type
# box. `use_metadata_tags` writes every key the output is given into the Keys
# list, so passed on these would sit in the film twice, beside the header the
# muxer writes anyway, and FFmpeg 7+ reads such a pair back as "a;b".
DROP_DEMUXED_TAGS: tuple[str, ...] = (
    "-metadata",
    "creation_time=",
    "-metadata",
    "major_brand=",
    "-metadata",
    "minor_version=",
    "-metadata",
    "compatible_brands=",
)

# A later FFmpeg pass over a finished film (the music mix) rebuilds the
# container, and a complex filtergraph switches off FFmpeg's own default
# metadata mapping, so the capture tag is mapped across by hand. The pass's
# caller restores the movie header with `carry_capture_instant`.
CARRY_CONTAINER_METADATA: tuple[str, ...] = (
    "-map_metadata",
    "0",
    *DROP_DEMUXED_TAGS,
    "-movflags",
    "+use_metadata_tags",
)

# ISO BMFF dates count seconds from 1904 in the movie, track and media headers,
# each a full box opening with version, flags, creation and modification time.
_MP4_EPOCH = datetime(1904, 1, 1, tzinfo=UTC)
_DATED_BOXES = frozenset({b"mvhd", b"tkhd", b"mdhd"})
_DATED_PARENTS = frozenset({b"moov", b"trak", b"mdia"})
_MAX_32_BIT = 0xFFFFFFFF


def _asset_offset(asset: Asset) -> timedelta | None:
    """The UTC offset the picture was shot at, or None when nothing says."""
    local = asset.local_date_time
    if local is not None:
        naive_local = local.replace(tzinfo=UTC) if local.tzinfo is None else local
        raw = naive_local - asset.file_created_at
        return _QUARTER_HOUR * round(raw / _QUARTER_HOUR)

    original = asset.exif_info.date_time_original if asset.exif_info else None
    if original is not None:
        return original.utcoffset()
    return None


def _dated(assets: Iterable[Asset]) -> list[tuple[datetime, datetime, timedelta]]:
    """Each picture with a usable time: its local wall clock, its instant and its offset."""
    return [
        (asset.file_created_at + offset, asset.file_created_at, offset)
        for asset in assets
        if (offset := _asset_offset(asset)) is not None
    ]


def _modal_offset(dated: list[tuple[datetime, datetime, timedelta]]) -> timedelta:
    """The offset most pictures share; a tie goes to the one whose pictures run latest."""
    counts = Counter(offset for _, _, offset in dated)
    latest_per_offset = {
        offset: max(wall for wall, _, own in dated if own == offset) for offset in counts
    }
    return max(counts, key=lambda offset: (counts[offset], latest_per_offset[offset]))


def _as_day(value: date) -> date:
    return value.date() if isinstance(value, datetime) else value


def _logical_day(
    memory_type: str | None, date_start: date | None, date_end: date | None
) -> date | None:
    """The day a film is about: the last day of its period or window.

    On This Day is about the anniversary in the year it is made for: its window
    spans the same day in earlier years, so the day is the anniversary one year
    after the latest of them. Every other film, a calendar period, a trip, a
    person, an album or a free-text request, ends where its window ends.
    None when the film has no window.
    """
    if date_end is None:
        return None
    end = _as_day(date_end)
    if memory_type == MemoryType.ON_THIS_DAY:
        anniversary = on_this_day_anniversary(_as_day(date_start or end), end)
        return same_day_in_year(anniversary, anniversary.year + 1)
    return end


def film_date(
    *,
    mode: str,
    memory_type: str | None,
    date_start: date | None,
    date_end: date | None,
    assets: Iterable[Asset],
    now: datetime | None = None,
) -> datetime:
    """The instant an uploaded film is filed under, with its UTC offset.

    ``logical`` (the default) is the last second of the day the film is about
    (`_logical_day`), on the wall clock of the zone most of its pictures were
    shot in, else this machine's zone on that day. It never runs past ``now``:
    this year's film made in December is about the year so far, so it is filed
    when it was made, told in that same zone. ``created`` is ``now``, when the
    film was made, in this machine's zone. A film with no window falls back to
    ``created``: no single clip's date says what a whole film is about.
    """
    made = now or datetime.now(UTC).astimezone()
    if mode == "created":
        return made
    day = _logical_day(memory_type, date_start, date_end)
    if day is None:
        return made
    wall_clock = datetime.combine(day, _LAST_SECOND)
    dated = _dated(assets)
    # Without a zone on any picture, the machine's zone as it stood on that day,
    # summer or winter time included.
    logical = (
        wall_clock.replace(tzinfo=timezone(_modal_offset(dated)))
        if dated
        else wall_clock.astimezone()
    )
    return made.astimezone(logical.tzinfo) if made < logical else logical


def film_capture_instant(assets: Iterable[Asset]) -> datetime | None:
    """The latest picture's instant, told in the timezone most pictures were shot in.

    A picture's offset is ``localDateTime - fileCreatedAt`` rounded to the
    quarter hour (every real zone is a multiple of one), or the offset EXIF's
    ``dateTimeOriginal`` carries when Immich reports no local clock. Offsets are
    counted; the most common one wins, ties going to the one whose own pictures
    run latest. "Latest" is by local wall clock. A photos-only album's still
    takes its uploaded film's own date this way.

    Returns None when no picture carries a usable time.
    """
    dated = _dated(assets)
    if not dated:
        return None
    last_instant = max(dated)[1]
    return last_instant.astimezone(timezone(_modal_offset(dated)))


def capture_metadata_args(captured_at: datetime | None) -> list[str]:
    """FFmpeg ``-metadata`` arguments stamping a film with its local capture time.

    The QuickTime key keeps the offset, which is what Immich's exiftool pass
    reads to recover the local time and zone; FFmpeg only writes it with
    ``-movflags +use_metadata_tags``. The UTC instant goes into the movie header
    afterwards (`stamp_capture_instant`): passed here as ``creation_time`` it
    would be written a second time into the Keys list.
    """
    if captured_at is None:
        return []
    local = captured_at.replace(microsecond=0)
    return ["-metadata", f"com.apple.quicktime.creationdate={local.isoformat()}"]


def _boxes(handle: BinaryIO, start: int, end: int) -> Iterator[tuple[bytes, int, int]]:
    """Each box between ``start`` and ``end``: its type, payload start and end."""
    position = start
    while position + 8 <= end:
        handle.seek(position)
        size, kind = struct.unpack(">I4s", handle.read(8))
        header = 8
        if size == 1:
            (size,) = struct.unpack(">Q", handle.read(8))
            header = 16
        elif size == 0:
            size = end - position
        if size < header:
            return
        yield kind, position + header, position + size
        position += size


def _dated_payloads(handle: BinaryIO, start: int, end: int) -> Iterator[tuple[bytes, int]]:
    for kind, payload, box_end in _boxes(handle, start, end):
        if kind in _DATED_BOXES:
            yield kind, payload
        elif kind in _DATED_PARENTS:
            yield from _dated_payloads(handle, payload, box_end)


def _header_layout(handle: BinaryIO, payload: int) -> str:
    handle.seek(payload)
    return ">QQ" if handle.read(1) == b"\x01" else ">II"


def _write_header_times(film: Path, seconds: int) -> None:
    with film.open("r+b") as handle:
        end = handle.seek(0, os.SEEK_END)
        for _kind, payload in list(_dated_payloads(handle, 0, end)):
            layout = _header_layout(handle, payload)
            if layout == ">II" and seconds > _MAX_32_BIT:
                continue
            handle.seek(payload + 4)
            handle.write(struct.pack(layout, seconds, seconds))


def _movie_header_seconds(film: Path) -> int:
    with film.open("rb") as handle:
        end = handle.seek(0, os.SEEK_END)
        for kind, payload in _dated_payloads(handle, 0, end):
            if kind == b"mvhd":
                layout = _header_layout(handle, payload)
                handle.seek(payload + 4)
                return struct.unpack(layout, handle.read(struct.calcsize(layout)))[0]
    return 0


def stamp_capture_instant(film: Path, captured_at: datetime | None) -> None:
    """Write the capture instant into a finished film's movie, track and media headers.

    This is the film's one ``creation_time``, the UTC instant players and
    ffprobe read. It is patched in place: FFmpeg's only way to set it, a
    ``creation_time`` key, also copies it into the Keys list once
    ``use_metadata_tags`` is on.
    """
    if captured_at is None or not film.is_file():
        return
    _write_header_times(film, int((captured_at - _MP4_EPOCH).total_seconds()))


def carry_capture_instant(source: Path, film: Path) -> None:
    """Give a film rebuilt from ``source`` (a music mix) the source's header instant."""
    if not (source.is_file() and film.is_file()):
        return
    seconds = _movie_header_seconds(source)
    if seconds:
        _write_header_times(film, seconds)
