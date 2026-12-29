"""The action in the part of a clip a film shows, measured once and banked for every later cut.

Only that part is fetched, by byte range, and read on the processor. Without the face detector, or
for a clip that can't be read, the answer is that nobody knows, and the shot plays as it is.
"""

from __future__ import annotations

import logging
import struct
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx
from sqlalchemy.exc import SQLAlchemyError

from immich_memories.analysis.clips.bound_sample import source_metadata_digest
from immich_memories.analysis.clips.head_moves import RATE, head_moves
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
        self._parts: dict[str, dict[str, Any]] = {}
        self._detector: FaceDetector | None = None
        self._blind = False
        self._unread = 0

    def __call__(self, part: ShotPart) -> Action | None:
        asset = part.asset
        if asset.id not in self._parts:
            self._parts[asset.id] = self._banked(asset)
        known, key = self._parts[asset.id], f"{part.begins:.2f}-{part.ends:.2f}"
        if key not in known:
            measured = self._measure(part)
            if measured is None:
                return None
            known[key] = measured
            self._pending.motion_residual(
                asset_id=asset.id,
                producer=PRODUCER,
                source_digest=source_metadata_digest(asset),
                measured=known,
            )
        row = known[key]
        return Action(**row) if row else None

    def flush(self) -> None:
        """Bank what was measured and not written yet, and say how many clips couldn't be read."""
        if self._unread:
            logger.warning(
                "%d clip(s) could not be read for the action in them; they play at one speed",
                self._unread,
            )
            self._unread = 0
        try:
            self._pending.flush()
        except SQLAlchemyError as error:
            logger.warning(
                "The action in the clips was not saved (%s); the next film measures it again",
                type(error).__name__,
            )

    def _banked(self, asset: Asset) -> dict[str, Any]:
        digests = {asset.id: source_metadata_digest(asset)}
        try:
            banked = banked_motion_residuals(self._store, digests, PRODUCER)
        except SQLAlchemyError as error:
            logger.debug("Saved actions can't be read: %s", type(error).__name__)
            return {}
        return dict(banked.get(asset.id, {}))

    def _measure(self, part: ShotPart) -> dict[str, float] | None:
        """The action as it is banked, empty without one; None when nobody could look."""
        detector = self._faces()
        if detector is None:
            return None
        try:
            with tempfile.TemporaryDirectory(prefix="editorial-action-") as directory:
                index = PlaybackIndex(
                    lambda start, length: self._read(part.asset.id, start, length)
                )
                pictures = index.pictures(
                    part.begins,
                    part.ends,
                    rate=RATE,
                    width=_LONGEST,
                    workdir=Path(directory),
                    longest=True,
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
            # WHY: a ramp is an extra; without one the shot plays as it was filmed.
            logger.debug("Could not read a clip for the action in it: %s", type(error).__name__)
            self._unread += 1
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
