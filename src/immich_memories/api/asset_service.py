"""Asset-related API service."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path
from typing import Any, TypeVar

import httpx

from immich_memories.api.models import Asset, AssetFace, Stack
from immich_memories.api.outage import OutageRequest
from immich_memories.api.video_clock import with_clocks_set
from immich_memories.logging_config import TRIED_AGAIN
from immich_memories.tracking.timed import timed
from immich_memories.transient_http import TRANSIENT_STATUS

RequestFn = Callable[..., Any]
DEFAULT_DOWNLOAD_LIMIT = 25 * 1024**3

READ_RETRY_DELAYS = (1.0, 2.0, 4.0, 8.0, 15.0, 15.0)
_T = TypeVar("_T")

logger = logging.getLogger(__name__)


def _is_transient(exc: Exception) -> bool:
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in TRANSIENT_STATUS
    return isinstance(exc, (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError))


async def _retrying(
    label: str, attempt: Callable[[], Awaitable[_T]], outage: OutageRequest | None = None
) -> _T:
    """Retry an idempotent GET across a brief outage, with 45 seconds of backoff.

    A timeout, a dropped connection, 429 or a 5xx is worth another try; a 404
    or a size mismatch answers the same every time, so it raises at once. With an
    ``outage``, a run whose Immich is away waits for it and starts over.
    """
    while True:
        try:
            answer = await _backing_off(label, attempt, outage)
        except httpx.HTTPError as exc:
            if outage is None or not _is_transient(exc):
                raise
            if not await outage.again(refused=isinstance(exc, httpx.HTTPStatusError)):
                raise
        else:
            if outage is not None:
                outage.answered()
            return answer


async def _backing_off(
    label: str, attempt: Callable[[], Awaitable[_T]], outage: OutageRequest | None
) -> _T:
    delays = READ_RETRY_DELAYS if outage is None else outage.delays(READ_RETRY_DELAYS)
    for backoff in delays:
        try:
            return await attempt()
        except httpx.HTTPError as exc:
            if not _is_transient(exc) or (outage is not None and outage.joins_the_wait()):
                raise
            logger.warning(
                "%s failed (%s), retrying in %.0fs",
                label,
                type(exc).__name__,
                backoff,
                extra=TRIED_AGAIN,
            )
            await asyncio.sleep(backoff)
    return await attempt()


def _box_position(box: dict[str, Any]) -> tuple[float, float]:
    """Top-left corner of a text box's quadrilateral, for a reading-order sort."""
    xs: list[float] = [v for n in (1, 2, 3, 4) if isinstance(v := box.get(f"x{n}"), (int, float))]
    ys: list[float] = [v for n in (1, 2, 3, 4) if isinstance(v := box.get(f"y{n}"), (int, float))]
    return (min(ys) if ys else 0.0, min(xs) if xs else 0.0)


def _joined_ocr_text(data: object) -> str | None:
    """Immich's OCR answer: a list of text boxes, not one string (#2062)."""
    if not isinstance(data, list):
        return None
    boxes = [box for box in data if isinstance(box, dict) and box.get("text")]
    if not boxes:
        return None
    boxes.sort(key=_box_position)
    return "\n".join(str(box["text"]) for box in boxes) or None


def large_original_size(asset: Asset) -> int | None:
    """Bound an oversized original by its metadata, never by a Live Photo's still size."""
    if asset.live_photo_video_id:
        return None
    size = getattr(getattr(asset, "exif_info", None), "file_size_in_byte", None)
    return size if type(size) is int and size > DEFAULT_DOWNLOAD_LIMIT else None


class AssetService:
    """Asset retrieval and download operations against the Immich API."""

    def __init__(
        self,
        request_fn: RequestFn,
        base_url: str,
        get_client: Callable[[], httpx.AsyncClient],
        outage_of: Callable[[str, str], OutageRequest | None] = lambda _url, _file: None,
    ) -> None:
        self._request = request_fn
        self._base_url = base_url
        self._get_client = get_client
        self._outage_of = outage_of

    async def get_asset(self, asset_id: str) -> Asset:
        """Get a specific asset by ID."""
        data = await self._request("GET", f"/assets/{asset_id}")
        [data] = await with_clocks_set(self._request, [data])
        return Asset(**data)

    async def get_stacks(self) -> list[Stack]:
        """Every stack this account's key can see; needs `stack.read`, checked by the caller."""
        data = await self._request("GET", "/stacks")
        return [Stack(**row) for row in data] if isinstance(data, list) else []

    async def create_stack(self, asset_ids: Sequence[str]) -> str:
        """Stack these assets, the first on top, and return the stack's id; needs `stack.create`.

        An asset already in a stack brings that stack along: Immich merges them into this one.
        """
        data = await self._request("POST", "/stacks", json={"assetIds": list(asset_ids)})
        return str(data.get("id") or "") if isinstance(data, dict) else ""

    async def get_duplicate_groups(self) -> list[tuple[str, ...]]:
        """Immich's own duplicate groups, each as its assets' ids: one picture stored as
        several files, found by Immich's duplicate detection over the whole library."""
        data = await self._request("GET", "/duplicates")
        if not isinstance(data, list):
            return []
        return [
            tuple(str(asset["id"]) for asset in row.get("assets", ()) if isinstance(asset, dict))
            for row in data
            if isinstance(row, dict)
        ]

    async def get_asset_faces(self, asset_id: str) -> list[AssetFace]:
        """Every face Immich found in one asset, with where each sits.

        The asset endpoint names the people it recognised but hands back no
        geometry for them, so the boxes have their own endpoint.
        """
        rows = await self._request("GET", "/faces", params={"id": asset_id})
        return [AssetFace(**row) for row in rows] if isinstance(rows, list) else []

    async def get_asset_ocr_text(self, asset_id: str) -> str | None:
        """This asset's recognised text, read by Immich's own OCR job (2.2+).

        The endpoint answers a list of text boxes, each with its own `text` and the
        quadrilateral it sits in (`x1..y4`), not one joined string. Boxes are read back
        top-to-bottom, left-to-right by their own position -- the order Immich returns them
        in is not guaranteed to be reading order -- and joined one per line.

        An asset with no OCR data (never processed, or nothing readable in it) answers 404,
        which reads the same as no text: None, not an error.
        """
        from immich_memories.api.immich import ImmichNotFoundError

        try:
            data = await self._request("GET", f"/assets/{asset_id}/ocr")
        except ImmichNotFoundError:
            return None
        return _joined_ocr_text(data)

    async def get_asset_edits(self, asset_id: str) -> list[dict[str, Any]]:
        """The edits Immich's editor holds for this asset, in the order it applies them.

        Each is an `action` (crop, rotate, mirror) with its `parameters`. Immich keeps
        `updatedAt` and `isEdited` as they were when an edit is replaced, so this list is
        the only thing that tells one edit of a picture from another (#2479).
        """
        from immich_memories.api.immich import ImmichAPIError

        data = await self._request("GET", f"/assets/{asset_id}/edits")
        edits = data.get("edits") if isinstance(data, dict) else None
        if not isinstance(edits, list):
            raise ImmichAPIError("Immich answered the asset's edits without an edits list")
        return edits

    @timed("download.preview", items=1)
    async def get_asset_thumbnail(
        self, asset_id: str, size: str = "preview", *, edited: bool = False
    ) -> bytes:
        """Get asset thumbnail.

        ``edited`` asks for the render Immich's own editor produced (crop, rotate,
        mirror) instead of the untouched original; always JPEG or WebP, never HEIC.
        """
        params: dict[str, Any] = {"size": size}
        if edited:
            params["edited"] = "true"
        return await self._request("GET", f"/assets/{asset_id}/thumbnail", params=params)

    def get_video_playback_url(self, asset_id: str) -> str:
        """Get the video playback URL for streaming/preview."""
        return f"{self._base_url}/api/assets/{asset_id}/video/playback"

    def get_video_original_url(self, asset_id: str) -> str:
        """Get the URL for the original video file."""
        return f"{self._base_url}/api/assets/{asset_id}/original"

    async def get_video_playback(self, asset_id: str) -> bytes:
        """The whole playback rendition, in memory.

        Sized for Live Photo companions (a few seconds); a full video goes to
        disk through `download_playback` instead.
        """
        return await self._request("GET", f"/assets/{asset_id}/video/playback")

    async def get_video_playback_range(
        self, asset_id: str, start: int, length: int
    ) -> tuple[bytes, int]:
        """``length`` bytes of the playback rendition from ``start``, and its full size.

        A server that ignores the range answers the whole rendition; the asked bytes are cut
        from it, so the caller sees the same answer either way. A refusal raises
        ``httpx.HTTPStatusError`` with the server's status.
        """
        url = f"/api/assets/{asset_id}/video/playback"

        async def attempt() -> httpx.Response:
            answer = await self._get_client().get(
                url,
                headers={"Range": f"bytes={start}-{start + length - 1}"},
            )
            answer.raise_for_status()
            return answer

        response = await _retrying(
            f"Playback range of {asset_id}", attempt, self._outage_of(url, asset_id)
        )
        if response.status_code != 206:
            return response.content[start : start + length], len(response.content)
        return response.content, int(response.headers["content-range"].rpartition("/")[2])

    @timed("download.original", items=1)
    async def download_asset(
        self,
        asset_id: str,
        output_path: Path,
        max_size_bytes: int = DEFAULT_DOWNLOAD_LIMIT,
        *,
        expected_size_bytes: int | None = None,
        edited: bool = False,
    ) -> Path:
        """Download an original, bounded by its known size or the fallback limit.

        A caller with original-file metadata may supply an exact size above the
        fallback limit. Both oversized and incomplete transfers then fail.

        ``edited`` asks for Immich's own edited render (crop, rotate, mirror)
        instead of the untouched original. Its size is unrelated to the
        original's -- `fileSizeInByte` describes the file this never downloads --
        so any `expected_size_bytes` is ignored and the transfer is only bounded
        by `max_size_bytes`.

        Raises:
            ValueError: If download exceeds its bound or differs from the expected size.
        """
        if edited:
            expected_size_bytes = None
        max_size_bytes = _download_bound(max_size_bytes, expected_size_bytes)
        return await self._stream_to(
            f"/api/assets/{asset_id}/original",
            asset_id,
            output_path,
            max_size_bytes,
            expected_size_bytes,
            params={"edited": "true"} if edited else None,
        )

    @timed("download.playback", items=1)
    async def download_playback(self, asset_id: str, output_path: Path) -> Path:
        """Stream the video's playback rendition to a file, never holding it in memory."""
        return await self._stream_to(
            f"/api/assets/{asset_id}/video/playback",
            asset_id,
            output_path,
            DEFAULT_DOWNLOAD_LIMIT,
            None,
        )

    async def _stream_to(
        self,
        url: str,
        asset_id: str,
        output_path: Path,
        max_size_bytes: int,
        expected_size_bytes: int | None,
        *,
        params: dict[str, str] | None = None,
    ) -> Path:
        output_path.parent.mkdir(parents=True, exist_ok=True)

        async def attempt() -> Path:
            async with self._get_client().stream("GET", url, params=params) as response:
                response.raise_for_status()
                _check_content_length(
                    response.headers.get("content-length", ""),
                    asset_id,
                    max_size_bytes,
                    expected_size_bytes,
                )
                complete = False
                try:
                    await _write_bounded(
                        response, output_path, asset_id, max_size_bytes, expected_size_bytes
                    )
                    complete = True
                finally:
                    if not complete:
                        output_path.unlink(missing_ok=True)
            return output_path

        return await _retrying(f"Download of {asset_id}", attempt, self._outage_of(url, asset_id))


def _download_bound(max_size_bytes: int, expected_size_bytes: int | None) -> int:
    if expected_size_bytes is None:
        return max_size_bytes
    if type(expected_size_bytes) is not int or expected_size_bytes <= 0:
        raise ValueError("Expected original size must be a positive integer")
    return expected_size_bytes


def _check_content_length(
    header: str, asset_id: str, max_size_bytes: int, expected_size_bytes: int | None
) -> None:
    try:
        content_length = int(header)
    except (ValueError, OverflowError):
        return
    if content_length > max_size_bytes:
        raise ValueError(
            f"Asset {asset_id} size ({content_length} bytes) exceeds limit ({max_size_bytes} bytes)"
        )
    if expected_size_bytes is not None and content_length != expected_size_bytes:
        raise ValueError(f"Asset {asset_id} header differs from its expected size")


async def _write_bounded(
    response: httpx.Response,
    output_path: Path,
    asset_id: str,
    max_size_bytes: int,
    expected_size_bytes: int | None,
) -> None:
    bytes_downloaded = 0
    with output_path.open("wb") as f:
        async for chunk in response.aiter_bytes(chunk_size=1024**2):
            bytes_downloaded += len(chunk)
            if bytes_downloaded > max_size_bytes:
                raise ValueError(
                    f"Download for asset {asset_id} exceeded size limit ({max_size_bytes} bytes)"
                )
            f.write(chunk)
    if expected_size_bytes is not None and bytes_downloaded != expected_size_bytes:
        raise ValueError(f"Download for asset {asset_id} differs from its expected size")
