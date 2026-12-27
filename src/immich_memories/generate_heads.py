"""The heads a film's photos show and Immich has no face for, given to the crop (`photos.found_heads`).

The look that fills the screen asks for them. An install without the encoder, or a film with too
few faces to learn from, crops by the faces Immich knows, as it always did.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

from immich_memories.api.models import Asset, AssetFace, AssetType
from immich_memories.processing.shot_faces import face_shares, read_face_boxes

if TYPE_CHECKING:
    from immich_memories.generate import GenerationParams
    from immich_memories.photos.found_heads import Box, Head, HeadFinder

__all__ = ["FilmHeads"]

logger = logging.getLogger(__name__)

# Found heads are written like Immich's boxes, in the pixels of a rendition this large.
_SCALE = 10_000


class _FoundFace(AssetFace):
    """A head Immich has no face for."""

    likely_area: float


class FilmHeads:
    """One film's finder, opened the first time a photo needs it and shared by every redraw."""

    def __init__(self) -> None:
        self._finder: HeadFinder | None = None
        self._opened = False
        self._lock = threading.Lock()

    def __deepcopy__(self, _memo: dict[int, object]) -> FilmHeads:
        # WHY: this is working state inside the render's settings, and a lock can't be copied.
        return FilmHeads()

    def on(
        self, asset: Asset, params: GenerationParams, *, frame: Path | None = None
    ) -> Asset | None:
        """``asset`` with every head known on it, or None when nobody could tell who is there.

        ``frame`` is a still taken from a video: Immich looked for faces in another picture, so
        only what is found in this one counts.
        """
        if asset.is_video and frame is None:
            return None
        faces = None if frame is not None else read_face_boxes(asset, params.client)
        if frame is not None:
            asset = asset.model_copy(update={"faces": [], "people": _without_faces(asset)})
        elif faces and not face_shares(asset):
            asset = asset.model_copy(update={"faces": faces})
        found = self._found(asset, params, frame)
        if found is None:
            return None if faces is None else asset
        return asset.model_copy(update={"faces": [*asset.faces, *_as_faces(found)]})

    def _found(
        self, asset: Asset, params: GenerationParams, frame: Path | None
    ) -> tuple[Head, ...] | None:
        try:
            finder = self._open(params)
            if finder is None:
                return None
            return finder.heads(
                asset.id if frame is None else f"{asset.id}:{frame}",
                lambda: _preview(asset, params) if frame is None else _pixels(frame.read_bytes()),
                face_shares(asset),
            )
        except Exception as exc:  # noqa: BLE001 - a photo is cropped by its known faces, never lost
            logger.warning("Heads Immich missed can't be looked for: %s", type(exc).__name__)
            return None

    def _open(self, params: GenerationParams) -> HeadFinder | None:
        with self._lock:
            if not self._opened:
                self._opened = True
                self._finder = _finder(params)
            return self._finder


def _finder(params: GenerationParams) -> HeadFinder | None:
    from immich_memories.photos.found_heads import HeadFinder
    from immich_memories.triage.encoder import DinoEncoder

    triage = params.config.triage
    if not triage.encoder_path.is_file():
        return None
    try:
        encoder = DinoEncoder.open(triage.encoder_path, provider=triage.provider)
    except ImportError:
        return None
    return HeadFinder(encoder, lambda: _examples(params))


def _examples(params: GenerationParams) -> Iterator[tuple[str, np.ndarray, Sequence[Box]]]:
    """The film's photos with faces on them, in an order that spreads them over the film."""
    photos = [clip.asset for clip in params.clips if clip.asset.type == AssetType.IMAGE]
    for asset in sorted(photos, key=lambda photo: photo.id):
        faces = read_face_boxes(asset, params.client)
        if not faces:
            continue
        shares = face_shares(asset.model_copy(update={"faces": faces, "people": []}))
        pixels = _example_pixels(asset, params) if shares else None
        if pixels is not None:
            yield asset.id, pixels, shares


def _example_pixels(asset: Asset, params: GenerationParams) -> np.ndarray | None:
    try:
        return _preview(asset, params)
    except Exception as exc:  # noqa: BLE001 - one photo less to learn from, never the whole search
        logger.warning("A photo can't be used to learn what a head is: %s", type(exc).__name__)
        return None


def _preview(asset: Asset, params: GenerationParams) -> np.ndarray | None:
    """The photo as Immich shows it, from the cache selection filled or from the server."""
    from immich_memories.analysis.sources.thumbnail_prefetch import (
        THUMBNAIL_SIZE,
        cached_preview_bytes,
    )
    from immich_memories.cache.thumbnail_cache import ThumbnailCache

    cache = ThumbnailCache(params.config.cache.cache_path / "thumbnails")
    payload = cached_preview_bytes(cache, asset.id)
    if payload is None and params.client is not None:
        payload = params.client.get_asset_thumbnail(
            asset.id, THUMBNAIL_SIZE, edited=asset.is_edited
        )
    return None if payload is None else _pixels(payload)


def _pixels(payload: bytes) -> np.ndarray | None:
    import cv2

    return cv2.imdecode(np.frombuffer(payload, np.uint8), cv2.IMREAD_COLOR)


def _without_faces(asset: Asset) -> list:
    return [person.model_copy(update={"faces": []}) for person in asset.people]


def _as_faces(heads: Sequence[Head]) -> list[AssetFace]:
    return [
        _FoundFace(
            id=f"found-{number}",
            bounding_box_x1=round(left * _SCALE),
            bounding_box_y1=round(top * _SCALE),
            bounding_box_x2=round(right * _SCALE),
            bounding_box_y2=round(bottom * _SCALE),
            image_width=_SCALE,
            image_height=_SCALE,
            likely_area=area,
        )
        for number, ((left, top, right, bottom), area) in enumerate(heads)
    ]
