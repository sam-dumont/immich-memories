"""Where the faces sit in a shot, read once per run for the shots that could share a slot.

A shared slot crops each shot to its cell, and a shot whose crop would cut a face plays
alone (`processing.shot_layout`). Selection decides the slots, so it reads the faces too,
from the same endpoint a still's move reads them from (`with_face_boxes`), and only for a
shot that could pair at all (`shot_layout.pairable`).
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from immich_memories.api.models import Asset, AssetFace

__all__ = ["FaceShare", "ShotFaces", "face_shares", "read_face_boxes", "with_face_boxes"]

logger = logging.getLogger(__name__)

# A face as (left, top, right, bottom) shares of its frame.
FaceShare = tuple[float, float, float, float]


def with_face_boxes(asset: Asset, client: Any) -> Asset:
    """The asset with Immich's face boxes on it, for the move to frame.

    Immich's asset and search endpoints name the people in a picture but carry
    no geometry for them; the boxes come from their own endpoint, one request
    per still. A failed read leaves the still without faces: it moves toward
    its centre rather than failing the film. That covers every way the read can
    fail: Immich's refusal, a dropped connection, a reply this code cannot parse,
    and a household client reporting that the owning account could not read it.
    """
    if asset.faces or any(person.faces for person in asset.people):
        return asset
    faces = read_face_boxes(asset, client)
    return asset.model_copy(update={"faces": faces}) if faces else asset


def read_face_boxes(asset: Asset, client: Any) -> list[AssetFace] | None:
    """The faces Immich found on the asset: an empty list for none, None when it can't say."""
    import httpx

    from immich_memories.api.access_clients import AccountReadFailed
    from immich_memories.api.immich import ImmichAPIError

    if known := [*asset.faces, *(face for person in asset.people for face in person.faces)]:
        return known
    if client is None:
        return None
    try:
        return list(client.get_asset_faces(asset.id))
    except (ImmichAPIError, AccountReadFailed, httpx.HTTPError, OSError, ValueError) as exc:
        logger.debug("No face boxes for %s: %s", asset.id, type(exc).__name__)
        return None


def face_shares(asset: Asset) -> tuple[FaceShare, ...]:
    """The faces already on ``asset``, as shares of the frame each was found on."""
    faces = [*asset.faces, *(face for person in asset.people for face in person.faces)]
    return tuple(
        (
            face.bounding_box_x1 / face.image_width,
            face.bounding_box_y1 / face.image_height,
            face.bounding_box_x2 / face.image_width,
            face.bounding_box_y2 / face.image_height,
        )
        for face in faces
        if face.image_width > 0 and face.image_height > 0
    )


class ShotFaces:
    """One run's face reads: each shot's faces asked of Immich at most once."""

    def __init__(self, client: Any) -> None:
        self._client = client
        self._read: dict[str, Asset] = {}
        # Requests sent: a shot whose faces came with it costs none.
        self.requests = 0

    def __call__(self, asset: Asset) -> tuple[FaceShare, ...]:
        """The faces of ``asset``, read the first time it is asked about."""
        return face_shares(self.with_boxes(asset))

    def known(self, asset: Asset) -> tuple[FaceShare, ...] | None:
        """The same, but None when Immich couldn't say, which isn't the same as no face."""
        read = self._read.get(asset.id, asset)
        if boxes := face_shares(read):
            return boxes
        found = read_face_boxes(asset, self._client)
        return None if found is None else face_shares(asset.model_copy(update={"faces": found}))

    def with_boxes(self, asset: Asset) -> Asset:
        """``asset`` with its face boxes on it, read the first time it is asked about."""
        if asset.id not in self._read:
            if self._client is not None and not face_shares(asset):
                self.requests += 1
            self._read[asset.id] = with_face_boxes(asset, self._client)
        return self._read[asset.id]
