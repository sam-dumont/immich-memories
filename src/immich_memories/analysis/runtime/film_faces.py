"""Where a person's eyes are on a film's photos, read from their previews on this machine,
once: the store keeps them for the next film.

The detector comes with the app and runs on any processor. Where it can't run there is no run of
faces: one line in the log says so, and the film is what it would have been.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Callable
from typing import TYPE_CHECKING

from immich_memories.analysis.runtime.film_bodies import face_of
from immich_memories.photos.face_eyes import READ_WITH
from immich_memories.store.face_readings import Asked
from immich_memories.store.photo_eyes import PhotoEyes

if TYPE_CHECKING:
    from immich_memories.api.models import Asset
    from immich_memories.db import Store
    from immich_memories.photos.body_outlines import Box
    from immich_memories.photos.face_eyes import EyeFinder, SeenEyes

__all__ = ["FilmFaces"]

logger = logging.getLogger(__name__)


class FilmFaces:
    """Whose face is where, and the eyes in it."""

    def __init__(
        self,
        store: Store,
        read_preview: Callable[[str], bytes | None],
        with_boxes: Callable[[Asset], Asset],
    ) -> None:
        self._saved, self._told = PhotoEyes(store), False
        self._read_preview, self._with_boxes = read_preview, with_boxes
        self._finder: EyeFinder | None = None
        self._unusable = False

    def ready(self) -> bool:
        """Whether eyes can be read here at all; says why not, once a film."""
        from immich_memories.photos.face_eyes import EyeFinder

        if self._finder is not None or self._unusable:
            return self._finder is not None
        try:
            self._finder = EyeFinder()
        except Exception as exc:  # noqa: BLE001 - a film never fails for an effect it can do without
            self._unusable = True
            logger.warning(
                "No run of faces: the face detector can't be used (%s)", type(exc).__name__
            )
        return self._finder is not None

    def face(self, asset: Asset, person_id: str) -> Box | None:
        """Where the person's face is, in shares of the photo; None without exactly one."""
        return face_of(self._with_boxes(asset), person_id)

    def eyes(self, asset: Asset, face: Box) -> SeenEyes | None:
        preview = self._read_preview(asset.id)
        if preview is None:
            return None
        where = " ".join(f"{side:.4f}" for side in face)
        asked = Asked(asset.id, where, hashlib.sha256(preview).hexdigest())
        known = self._saved.known([asset.id], READ_WITH)
        if asked in known:
            return known[asked]
        try:
            seen = self._read(preview, face)
        except Exception:  # WHY: one photo less to choose from, never the film
            logger.debug("A photo's eyes could not be read", exc_info=True)
            return None
        if not self._saved.keep({asked: seen}, READ_WITH) and not self._told:
            self._told = True
            logger.warning("Eyes can't be saved: the next film with them reads them again")
        return seen

    def _read(self, preview: bytes, face: Box) -> SeenEyes | None:
        import cv2
        import numpy as np

        assert self._finder is not None  # noqa: S101
        picture = cv2.imdecode(np.frombuffer(preview, np.uint8), cv2.IMREAD_COLOR)
        if picture is None:
            raise ValueError("The preview is no picture")
        return self._finder.eyes(picture, face)
