"""The heads a film's photos show and Immich has no face for, given to the crop (`photos.found_heads`).

The look that fills the screen asks for them. An install without the encoder, or a film with too
few faces to learn from, crops by the faces Immich knows, as it always did.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Iterator, Mapping, Sequence
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

from immich_memories.analysis.facts.framing_target import Surroundings
from immich_memories.api.models import Asset, AssetFace, AssetType
from immich_memories.db import opened_store
from immich_memories.processing.shot_faces import face_shares, read_face_boxes

if TYPE_CHECKING:
    from immich_memories.generate import GenerationParams
    from immich_memories.photos.found_heads import Example, Head, HeadFinder, Seen
    from immich_memories.photos.main_outline import Outline
    from immich_memories.store.photo_heads import PhotoHeads

__all__ = ["FilmHeads"]

logger = logging.getLogger(__name__)

# Found heads are written like Immich's boxes, in the pixels of a rendition this large.
_SCALE = 10_000


class _SeenFace(AssetFace):
    """A head Immich has no face for, or a face of its own with that person's outline."""

    likely_area: float | None = None
    outline: tuple[float, float, float, float] | None = None


class _SeenAsset(Asset):
    """A photo with where it has something to see besides its people."""

    surroundings: Surroundings = Surroundings()


class FilmHeads:
    """One film's finder, opened the first time a photo needs it and shared by every redraw."""

    def __init__(self, told: Mapping[str, Seen | None] | None = None) -> None:
        # What the app saw on these photos, for a render worker: it needs no finder for them.
        self._told = told or {}
        self._finder: HeadFinder | None = None
        self._opened = False
        self._warned = False
        self._lock = threading.Lock()

    def __deepcopy__(self, _memo: dict[int, object]) -> FilmHeads:
        # WHY: this is working state inside the render's settings, and a lock can't be copied.
        return FilmHeads(self._told)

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
        if faces is None and (found is None or found.heads is None):
            return None
        if found is None:
            return asset
        known = {name: getattr(asset, name) for name in type(asset).model_fields}
        known["faces"] = [*asset.faces, *_as_faces(found.heads or ())]
        seen = _SeenAsset.model_construct(**known, surroundings=found.surroundings)
        return _outlined(seen, found.outline)

    def seen_on(self, asset: Asset, params: GenerationParams) -> Seen | None:
        """What a photo shows besides the faces Immich has, to tell somebody else."""
        if not face_shares(asset) and (faces := read_face_boxes(asset, params.client)):
            asset = asset.model_copy(update={"faces": faces})
        return self._found(asset, params, None)

    def _found(self, asset: Asset, params: GenerationParams, frame: Path | None) -> Seen | None:
        if frame is None and asset.id in self._told:
            return self._told[asset.id]
        try:
            finder = self._open(params)
            if finder is None:
                return None
            return finder.look(
                asset.id,
                lambda: _preview(asset, params) if frame is None else _pixels(frame.read_bytes()),
                face_shares(asset),
                frame="" if frame is None else str(frame),
            )
        except Exception as exc:  # noqa: BLE001 - a photo is cropped by its known faces, never lost
            # Once: what fails on one photo mostly fails on every other.
            level = logging.DEBUG if self._warned else logging.WARNING
            self._warned = True
            logger.log(
                level,
                "Heads Immich missed can't be looked for (%s); photos are cropped by its faces",
                type(exc).__name__,
            )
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
    try:
        encoder = DinoEncoder.open(triage.encoder_path, provider=triage.provider)
    except (ImportError, FileNotFoundError):
        logger.info(
            "Heads Immich missed aren't looked for: the picture model isn't installed "
            "(immich-memories models fetch); photos are cropped by its faces"
        )
        return None
    return HeadFinder(encoder, lambda: _examples(params), _saved(params))


def _saved(params: GenerationParams) -> PhotoHeads | None:
    """The heads this run's store keeps; without an open one they are searched every time."""
    from immich_memories.store.photo_heads import PhotoHeads

    store = opened_store(params.config)
    return None if store is None else PhotoHeads(store)


def _examples(params: GenerationParams) -> Iterator[Example]:
    """The film's photos with faces on them, in an order that spreads them over the film."""
    from immich_memories.photos.found_heads import Example

    photos = [clip.asset for clip in params.clips if clip.asset.type == AssetType.IMAGE]
    for asset in sorted(photos, key=lambda photo: photo.id):
        shares = face_shares(asset)
        if not shares and (faces := read_face_boxes(asset, params.client)):
            shares = face_shares(asset.model_copy(update={"faces": faces}))
        if shares:
            yield Example(asset.id, partial(_example_pixels, asset, params), shares)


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


def _outlined(asset: Asset, outline: Outline | None) -> Asset:
    """``asset`` with the outline on every face of its main person."""
    if outline is None:
        return asset
    left, top, right, bottom = outline.head

    def with_it(face: AssetFace) -> AssetFace:
        if face.image_width <= 0 or face.image_height <= 0:
            return face
        across = (face.bounding_box_x1 + face.bounding_box_x2) / 2 / face.image_width
        down = (face.bounding_box_y1 + face.bounding_box_y2) / 2 / face.image_height
        if not (left <= across <= right and top <= down <= bottom):
            return face
        return _SeenFace(**(face.model_dump() | {"outline": outline.around}))

    people = [
        person.model_copy(update={"faces": [with_it(face) for face in person.faces]})
        for person in asset.people
    ]
    return asset.model_copy(
        update={"faces": [with_it(face) for face in asset.faces], "people": people}
    )


def _as_faces(heads: Sequence[Head]) -> list[AssetFace]:
    return [
        _SeenFace(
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
