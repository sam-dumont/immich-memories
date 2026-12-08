"""A photos-only album keeps the cut's videos as stills, each stacked under its video.

A photo frame that can't play video still gets the moment: each video shot of the cut becomes
one still, the frame the film itself would hold for that shot. The still is a write to the
owner's Immich, made only by `runs album --photos-only`, `generate --create-album
--photos-only` and the run page's Make an album with Photos only ticked.

- The frame is the film's own pick: the source second the plan holds when the film shows the
  video as a still (`render_frame_seconds`), else the middle of the stretch the film plays,
  the one-frame rule of `processing.frame_sampling`. FFmpeg decodes it through the same
  `extract_frame_at` the film's video stills use.
- The still is uploaded with the video's capture time and zone (`film_capture_instant`), written
  into its EXIF as well, so Immich files it next to its video.
- It is stacked under its video, the video on top, so the library shows one moment, and a later
  film folds the still into its video like any other stack.
- Each still's id is kept per run and video in the cut's folder (`STILLS_FILE`). Making the
  album again reuses that still; one deleted or trashed in Immich is made again.
"""

from __future__ import annotations

import json
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from immich_memories.api.immich import ImmichNotFoundError
from immich_memories.api.models import AssetType
from immich_memories.operations.cut_revisions import pool_assets
from immich_memories.operations.film_storyboard import film_carriers, film_intervals
from immich_memories.processing.frame_sampling import even_timestamps
from immich_memories.security import write_secret_file

if TYPE_CHECKING:
    from immich_memories.api.models import Asset
    from immich_memories.config.loader import Config

STILLS_FILE = "album-stills.private.json"


class StillRefused(Exception):
    """A still could not be made, uploaded or stacked; the message names no setting."""


@dataclass(frozen=True)
class VideoShot:
    """One video the cut plays, and the second of it the still shows."""

    video_id: str
    frame_seconds: float


@dataclass(frozen=True)
class AlbumStills:
    """The stills a photos-only album holds for the cut's videos, in the cut's order."""

    ids: tuple[str, ...]
    made: int
    reused: int


def video_shots(attempt_dir: Path, edits: Mapping[str, Any] | None) -> list[VideoShot]:
    """The cut's video shots in capture order, each with the frame its still shows."""
    pool = pool_assets(attempt_dir)
    intervals = film_intervals(attempt_dir, edits)
    shots: dict[str, VideoShot] = {}
    for row in film_carriers(attempt_dir, edits):
        video_id = str(row.get("asset_id") or "")
        asset = pool.get(video_id)
        is_video = asset.type == AssetType.VIDEO if asset else row.get("kind") == "video"
        if video_id and is_video and video_id not in shots:
            shots[video_id] = VideoShot(video_id, _frame_seconds(row, intervals.get(video_id)))
    return list(shots.values())


def _frame_seconds(row: Mapping[str, Any], interval: tuple[float, float] | None) -> float:
    held = row.get("render_frame_seconds")
    if held is not None:
        return float(held)
    start, end = interval or (
        float(row.get("start_time") or 0.0),
        float(row.get("end_time") or row.get("seconds") or 0.0),
    )
    if end <= start:
        return start
    return round(start + even_timestamps(end - start, 1)[0], 3)


def album_stills(
    config: Config, client: Any, attempt_dir: Path, run_id: str, shots: Sequence[VideoShot]
) -> AlbumStills:
    """A still in Immich for each shot, stacked under its video: kept ones reused, the rest made.

    Raises `StillRefused` when a video cannot be read or a still cannot be made; Immich's own
    refusals (`ImmichAPIError`, `httpx.HTTPError`) pass through for the album step to word.
    """
    record_path = Path(attempt_dir) / STILLS_FILE
    record = _read_record(record_path)
    kept = record.setdefault(run_id, {})
    ids, made = [], 0

    def save() -> None:
        write_secret_file(record_path, json.dumps(record, indent=2, sort_keys=True))

    for shot in shots:
        entry = kept.get(shot.video_id) or {}
        still_id = entry.get("still") if _still_there(client, entry.get("still")) else None
        if still_id is None:
            still_id = _upload_still(config, client, shot)
            made += 1
            # Kept before the stack: a failure past here reuses this still, never a second copy.
            entry = kept[shot.video_id] = {"still": still_id, "stacked": False}
            save()
        if not entry.get("stacked"):
            client.create_stack([shot.video_id, still_id])
            entry["stacked"] = True
            save()
        ids.append(still_id)
    return AlbumStills(ids=tuple(ids), made=made, reused=len(ids) - made)


def _read_record(path: Path) -> dict[str, dict[str, dict[str, Any]]]:
    try:
        loaded = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return loaded if isinstance(loaded, dict) else {}


def _still_there(client: Any, still_id: object) -> bool:
    if not isinstance(still_id, str) or not still_id:
        return False
    try:
        return not client.get_asset(still_id).is_trashed
    except ImmichNotFoundError:
        return False


def _upload_still(config: Config, client: Any, shot: VideoShot) -> str:
    from immich_memories.delivery_timestamp import film_capture_instant

    video = client.get_asset(shot.video_id)
    captured_at = film_capture_instant([video]) or video.file_created_at
    with tempfile.TemporaryDirectory(prefix="album-still-") as scratch:
        source = _video_file(config, client, video, Path(scratch))
        if source is None:
            raise StillRefused("Immich did not hand over one of the cut's videos")
        still = Path(scratch) / f"{Path(video.original_file_name or video.id).stem}-still.jpg"
        if not _decode_frame(source, shot.frame_seconds, still):
            raise StillRefused("FFmpeg could not read a frame of one of the cut's videos")
        _stamp_capture_time(still, captured_at)
        return str(client.upload_asset(still, captured_at=captured_at))


def _video_file(config: Config, client: Any, video: Asset, scratch: Path) -> Path | None:
    """The video's original: from the video cache the film fills when it is on."""
    from immich_memories.api.asset_service import large_original_size
    from immich_memories.cache.video_cache import VideoDownloadCache

    if config.cache.video_cache_enabled:
        cache = VideoDownloadCache(
            cache_dir=config.cache.video_cache_path,
            max_size_gb=config.cache.video_cache_max_size_gb,
            max_age_days=config.cache.video_cache_max_age_days,
        )
        return cache.download_or_get(client, video)
    target = scratch / f"original{Path(video.original_file_name or 'video.mp4').suffix}"
    return client.download_asset(video.id, target, expected_size_bytes=large_original_size(video))


def _decode_frame(source: Path, seconds: float, still: Path) -> bool:
    """One full-size frame at `seconds`, as the film's own video stills decode it."""
    from immich_memories.processing.frame_sampling import extract_frame_at
    from immich_memories.processing.hdr_utilities import still_sdr_filter
    from immich_memories.processing.probe_cache import ProbeCache, ProbeError

    try:
        width = (ProbeCache().get(source).resolution or (0, 0))[0]
    except (ProbeError, ValueError):
        width = 0
    frame = extract_frame_at(
        source,
        timestamp=seconds,
        width=width,
        output_path=still,
        video_filter=still_sdr_filter(source),
    )
    return frame is not None


_EXIF_IFD, _DATETIME_ORIGINAL, _OFFSET_TIME_ORIGINAL = 0x8769, 0x9003, 0x9011


def _stamp_capture_time(still: Path, captured_at: datetime) -> None:
    """The video's local time and zone in the still's EXIF: Immich reads a JPEG's clock there."""
    from PIL import Image

    with Image.open(still) as frame:
        pixels = frame.convert("RGB")
    exif = Image.Exif()
    details = exif.get_ifd(_EXIF_IFD)
    details[_DATETIME_ORIGINAL] = captured_at.strftime("%Y:%m:%d %H:%M:%S")
    # The ISO tail, "+02:00": strftime's "%:z" needs Python 3.12.
    details[_OFFSET_TIME_ORIGINAL] = (
        captured_at.isoformat()[-6:] if captured_at.tzinfo else "+00:00"
    )
    pixels.save(still, "JPEG", quality=95, exif=exif)
