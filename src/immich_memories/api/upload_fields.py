"""What an upload to Immich sends, and how long to wait on Immich to read it afterwards."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from immich_memories.api.compatibility import ResolvedApiVersion

UPLOAD_MEDIA_TYPES = {
    ".mov": "video/quicktime",
    ".mp4": "video/mp4",
    # A video's still for a photos-only album (operations/album_stills.py).
    ".jpg": "image/jpeg",
}

# The device identity the V2 upload stamps on its own assets. Read back by the
# cleanup below, so the two must stay the same string. Immich v3 dropped
# deviceId from both the upload form and the asset response, so on v3 only the
# provenance tag says a render is ours.
UPLOAD_DEVICE_ID = "immich-memories"


# Immich reads every upload in a background job (exiftool, ffprobe) that ends by
# writing the file's own tag list over the asset's tags, so a tag applied while
# that read runs is wiped (#1270). Only that read gives the exif a modifyDate.
READ_WAIT_POLLS = 120
# Immich reads a film once it reaches the front of its metadata queue, and a long film waits
# there behind its own thumbnails and transcode: a 1 GB year film was read after the minute a
# short film needs, and the read took its description back (#2540). The wait grows with the
# file, up to a quarter of an hour.
READ_WAIT_POLLS_PER_GB = 480
READ_WAIT_MAX_POLLS = 1800
# Reads with the asset unchanged before Immich counts as done rewriting it: each tag or
# description write makes it write the film's sidecar, then read the whole film again (Immich 3's
# ffprobe scans every packet) and write back what it read when that read began. The asset stays
# unchanged while it reads, so the quiet grows with the file: two quiet seconds passed while a
# 1 GB film was still being read, and the late read took its description and tags back (#2540).
SETTLE_POLLS = 4
SETTLE_POLLS_PER_GB = 60
SETTLE_MAX_POLLS = 240


class InvalidUploadResponse(ValueError):
    """Raised when Immich returns a malformed successful upload response."""


def build_upload_fields(
    version: ResolvedApiVersion,
    file_path: Path,
    modified_at: datetime,
    captured_at: datetime | None = None,
    shown_name: str | None = None,
) -> dict[str, str]:
    """Build deterministic request fields without opening or reading file contents.

    ``shown_name`` is the file name Immich should show; the file on disk keeps its own.

    ``captured_at`` is when the content itself happened, offset included; it is
    what files the asset in the Immich timeline. Without one the file's own
    mtime stands in, which puts the asset on the day it was written.
    V2 identity intentionally retains the legacy hash of the real filename and file size.
    """
    common_fields = {
        "fileCreatedAt": (captured_at or modified_at).isoformat(),
        "fileModifiedAt": modified_at.isoformat(),
    }
    if version is ResolvedApiVersion.V3:
        return {"filename": shown_name or file_path.name} | common_fields

    file_hash = hashlib.sha256(file_path.name.encode() + str(file_path.stat().st_size).encode())
    identity_fields = {
        "deviceAssetId": f"{UPLOAD_DEVICE_ID}-{file_hash.hexdigest()[:16]}",
        "deviceId": UPLOAD_DEVICE_ID,
    }
    # Both releases take `filename` and show it as the original file name.
    named = {"filename": shown_name} if shown_name else {}
    return identity_fields | named | common_fields


def file_sha1(file_path: Path) -> str:
    with file_path.open("rb") as f:
        return hashlib.file_digest(f, lambda: hashlib.sha1(usedforsecurity=False)).hexdigest()


def upload_asset_id(data: Any) -> str:
    if not isinstance(data, dict):
        raise InvalidUploadResponse("Upload response must contain a non-empty string id")
    asset_id = data.get("id")
    if not isinstance(asset_id, str) or not asset_id.strip():
        raise InvalidUploadResponse("Upload response must contain a non-empty string id")
    return asset_id


@dataclass(frozen=True)
class UploadWaits:
    """How long to wait on Immich for one upload, in polls: for its first read, and the quiet
    that counts as done rewriting it after each write. Both grow with the file."""

    read_polls: int = READ_WAIT_POLLS
    quiet_polls: int = SETTLE_POLLS


def upload_waits(size_bytes: int) -> UploadWaits:
    """The waits an upload of this size gets."""
    gigabytes = max(size_bytes, 0) / 1_000_000_000
    return UploadWaits(
        read_polls=min(
            READ_WAIT_POLLS + int(READ_WAIT_POLLS_PER_GB * gigabytes), READ_WAIT_MAX_POLLS
        ),
        quiet_polls=min(SETTLE_POLLS + int(SETTLE_POLLS_PER_GB * gigabytes), SETTLE_MAX_POLLS),
    )


def upload_media_type(file_path: Path) -> str:
    suffix = file_path.suffix.lower()
    try:
        return UPLOAD_MEDIA_TYPES[suffix]
    except KeyError as exc:
        raise ValueError(f"Unsupported upload file suffix: {suffix or '<none>'}") from exc
