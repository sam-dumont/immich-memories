"""Action and camera movement in the part of a clip a film shows, measured once and banked.

Only that part is fetched, by byte range, and read on the processor. Measuring a pan works
without the face detector that finds the action.
"""

from __future__ import annotations

import logging
import struct
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from itertools import pairwise, starmap
from pathlib import Path
from typing import TYPE_CHECKING, Any

import cv2
import httpx
import numpy as np
from sqlalchemy.exc import SQLAlchemyError

from immich_memories.analysis.clips.bound_sample import source_metadata_digest
from immich_memories.analysis.clips.head_moves import RATE, head_moves
from immich_memories.analysis.clips.own_movement import camera_shift
from immich_memories.analysis.clips.peak_action import Action, action_in
from immich_memories.api.access_clients import AccountReadFailed
from immich_memories.api.immich import ImmichAPIError
from immich_memories.api.models import Asset
from immich_memories.db import Store
from immich_memories.processing.playback_keyframes import PlaybackIndex
from immich_memories.store.cut_measurements import PendingMeasurements, banked_motion_residuals

if TYPE_CHECKING:
    from immich_memories.photos.face_detector import FaceDetector

__all__ = ["ShotActions", "ShotPart"]

logger = logging.getLogger(__name__)

PRODUCER = "shot-action-v1@heads-10fps-854"
_SHIFTS = "camera-shift-v1@10fps-160"
_WIDTH = 160

# The long side of the pictures heads are looked for in, and how sure the detector has to be.
_LONGEST = 854
_SURE = 0.7


@dataclass(frozen=True, slots=True)
class ShotPart:
    """The clip a shot plays, and the seconds of it the film shows."""

    asset: Asset
    begins: float
    ends: float


class ShotActions:
    """The action in a part of a clip, in seconds of that clip; None when it has none.

    ``read(asset_id, start, length)`` answers a byte range of the playback with its full size.
    """

    def __init__(self, store: Store, read: Callable[[str, int, int], tuple[bytes, int]]) -> None:
        self._store, self._read = store, read
        self._pending = PendingMeasurements(store)
        self._parts: dict[tuple[str, str], dict[str, Any]] = {}
        self._detector: FaceDetector | None = None
        self._blind = False
        self._unread = 0

    def __call__(self, part: ShotPart) -> Action | None:
        row = self._reading(part, PRODUCER, self._measure)
        return Action(**row) if row else None

    def camera_shifts(self, part: ShotPart) -> list[tuple[float, float]]:
        """The fitted movement of the view each tenth of a second, without a face detector."""
        shifts = self._reading(part, _SHIFTS, self._shifts)
        return [(x, y) for x, y in shifts] if shifts else []

    def _reading(self, part: ShotPart, producer: str, measure: Callable[[ShotPart], Any]) -> Any:
        asset = part.asset
        source = (asset.id, producer)
        if source not in self._parts:
            self._parts[source] = self._banked(asset, producer)
        known, key = self._parts[source], f"{part.begins:.2f}-{part.ends:.2f}"
        if key not in known:
            measured = measure(part)
            if measured is None:
                return None
            known[key] = measured
            self._pending.motion_residual(
                asset_id=asset.id,
                producer=producer,
                source_digest=source_metadata_digest(asset),
                measured=known,
            )
        return known[key]

    def flush(self) -> None:
        """Bank what was measured and not written yet, and say how many clips couldn't be read."""
        if self._unread:
            logger.warning("%d clip(s) could not be read for movement", self._unread)
            self._unread = 0
        try:
            self._pending.flush()
        except SQLAlchemyError as error:
            logger.warning(
                "The action in the clips was not saved (%s); the next film measures it again",
                type(error).__name__,
            )

    def _banked(self, asset: Asset, producer: str) -> dict[str, Any]:
        digests = {asset.id: source_metadata_digest(asset)}
        try:
            banked = banked_motion_residuals(self._store, digests, producer)
        except SQLAlchemyError as error:
            logger.debug("Saved actions can't be read: %s", type(error).__name__)
            return {}
        return dict(banked.get(asset.id, {}))

    def _pictures(self, part: ShotPart, width: int, *, longest: bool = False) -> np.ndarray | None:
        try:
            with tempfile.TemporaryDirectory(prefix="editorial-action-") as directory:
                index = PlaybackIndex(
                    lambda start, length: self._read(part.asset.id, start, length)
                )
                return index.pictures(
                    part.begins,
                    part.ends,
                    rate=RATE,
                    width=width,
                    workdir=Path(directory),
                    longest=longest,
                )[..., ::-1]
        except (
            AccountReadFailed,
            ImmichAPIError,
            httpx.HTTPError,
            OSError,
            ValueError,
            struct.error,
            subprocess.SubprocessError,
        ) as error:
            # WHY: the shot can still play as it was filmed.
            logger.debug("Could not read a clip for the action in it: %s", type(error).__name__)
            self._unread += 1
            return None

    def _shifts(self, part: ShotPart) -> list[tuple[float, float]] | None:
        pictures = self._pictures(part, _WIDTH)
        if pictures is None or len(pictures) < round((part.ends - part.begins) * RATE):
            return None
        grey = (cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) for frame in pictures)
        return list(starmap(camera_shift, pairwise(grey)))

    def _measure(self, part: ShotPart) -> dict[str, float] | None:
        """The action as it is banked, empty without one; None when nobody could look."""
        detector = self._faces()
        if detector is None:
            return None
        pictures = self._pictures(part, _LONGEST, longest=True)
        if pictures is None:
            return None
        moves = head_moves(pictures, lambda one: detector.faces(one, longest=_LONGEST))
        found = action_in(moves, len(pictures))
        if found is None:
            return {}
        return {
            "begins": round(part.begins + found.begins, 2),
            "peaks": round(part.begins + found.peaks, 2),
            "strength": round(found.strength, 2),
        }

    def _faces(self) -> FaceDetector | None:
        """The detector, opened for the first clip; None on an install it doesn't work on."""
        if self._detector is None and not self._blind:
            try:
                from immich_memories.photos.face_detector import FaceDetector

                self._detector = FaceDetector(_SURE)
            except Exception as error:  # WHY: OpenCV has its own errors, and may be missing whole
                self._blind = True
                logger.warning("Faces can't be found on this machine: no video changes speed")
                logger.debug("The face detector didn't open: %s", type(error).__name__)
        return self._detector
