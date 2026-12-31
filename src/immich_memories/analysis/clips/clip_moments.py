"""What each kept video shows, half second by half second.

A comparison can ask for the middle of a long video before the cut asks for a different part.
Keep both windows, each at most a minute. Read the playback by byte range and hold only a few
seconds of small pictures at once to measure movement, faces and the people in view.
"""

from __future__ import annotations

import logging
import struct
import subprocess
import tempfile
from collections.abc import Callable, Iterator, Mapping, Sequence
from functools import cache
from itertools import pairwise, starmap
from pathlib import Path
from typing import Protocol

import cv2
import httpx
import numpy as np
from sqlalchemy.exc import SQLAlchemyError

from immich_memories.analysis.clips.bound_sample import source_metadata_digest
from immich_memories.analysis.clips.happening import HALF_SECOND, Moment
from immich_memories.analysis.clips.own_movement import own_movement
from immich_memories.api.access_clients import AccountReadFailed
from immich_memories.api.models import Asset
from immich_memories.db import Store
from immich_memories.photos.body_outlines import Seen, how_large
from immich_memories.photos.face_detector import FaceDetector
from immich_memories.processing.playback_keyframes import PlaybackIndex
from immich_memories.store.cut_measurements import PendingMeasurements, banked_motion_residuals

logger = logging.getLogger(__name__)

# Earlier rows don't say which minute they measured.
PRODUCER = "clip-moments-v3"
_A_MINUTE = 60.0
_RATE = 8
_LONGER_SIDE = 480
# The movement is followed on a third of that; it is as clear there and nine times cheaper.
_SMALLER = 3
_AT_A_TIME = 10.0


def _start(around: float, duration: float) -> int:
    # Whole seconds keep every sample on the grid the parts start on.
    return int(max(0.0, min(around - _A_MINUTE / 2, duration - _A_MINUTE)))


class PeopleInView(Protocol):
    @property
    def key(self) -> str: ...

    def seen(self, picture: np.ndarray) -> Seen:
        """The people on a BGR picture."""
        ...


class ClipMoments:
    """Answers the moments of a video; an empty answer means it could not be read."""

    def __init__(
        self,
        *,
        assets: Mapping[str, Asset],
        store: Store,
        read: Callable[[str, int, int], tuple[bytes, int]],
        speech: Callable[[str, float], Sequence[tuple[float, float]]] = lambda _a, _s: (),
        open_people: Callable[[], PeopleInView | None] = lambda: None,
    ) -> None:
        self._assets, self._store, self._read = assets, store, read
        self._pending = PendingMeasurements(store)
        self._banked: dict[str, dict] | None = None
        self._failed: set[tuple[str, float]] = set()
        self._faces: FaceDetector | None = None
        self._open_people = cache(open_people)
        self.speech = speech

    def __call__(self, asset_id: str, around: float) -> list[Moment]:
        row = self._from_bank(asset_id)
        if row:
            first = _start(around, row["duration"])
            for start, moments in row["windows"]:
                if first == start:
                    return [Moment(*m) for m in moments]
        if (asset_id, around) in self._failed:
            return []
        return self._measure(asset_id, around, row)

    def shows_somebody_known(self, asset_id: str) -> bool:
        return any(person.name.strip() for person in self._assets[asset_id].people or ())

    def flush(self) -> None:
        try:
            self._pending.flush()
        except SQLAlchemyError as error:
            logger.debug("Clip moments were not kept: %s", type(error).__name__)

    def _producer(self) -> str:
        """Installing the outline model has every video read again, with the people."""
        people = self._open_people()
        return f"{PRODUCER}+{people.key}" if people else PRODUCER

    def _from_bank(self, asset_id: str) -> dict:
        if self._banked is None:
            digests = {a.id: source_metadata_digest(a) for a in self._assets.values()}
            self._banked = banked_motion_residuals(self._store, digests, self._producer())
        return self._banked.setdefault(asset_id, {})

    def _measure(self, asset_id: str, around: float, row: dict) -> list[Moment]:
        try:
            with tempfile.TemporaryDirectory(prefix="clip-moments-") as directory:
                index = PlaybackIndex(lambda start, length: self._read(asset_id, start, length))
                first = _start(around, index.duration)
                moments = self._moments(index, first, Path(directory))
        except AccountReadFailed:
            raise
        except (
            httpx.HTTPError, OSError, ValueError, struct.error, subprocess.SubprocessError, cv2.error,
        ) as error:  # fmt: skip
            logger.warning(
                "Could not look at %s to choose its part: %s", asset_id, type(error).__name__
            )
            self._failed.add((asset_id, around))
            return []
        # Keep the comparison and the cut together in the one row this source owns.
        windows = row.get("windows", [])[-1:]
        windows.append((first, moments))
        row.update(duration=index.duration, windows=windows)
        self._pending.motion_residual(
            asset_id=asset_id,
            producer=self._producer(),
            source_digest=source_metadata_digest(self._assets[asset_id]),
            measured=row,
        )
        return moments

    def _moments(self, index: PlaybackIndex, first: float, workdir: Path) -> list[Moment]:
        end = min(index.duration, first + _A_MINUTE)
        moments: list[Moment] = []
        while first < end - HALF_SECOND / 2:
            until = min(end, first + _AT_A_TIME)
            pictures = index.pictures(
                first, until, rate=_RATE, width=_LONGER_SIDE, workdir=workdir, longest=True
            )
            # The decoder may add the first picture of the next stretch, which is read with that one.
            moments += self._read_moments(pictures[: max(1, round((until - first) * _RATE))], first)
            first = until
        return moments

    def _read_moments(self, pictures: np.ndarray, first: float) -> Iterator[Moment]:
        self._faces = self._faces or FaceDetector()
        each = int(_RATE * HALF_SECOND)
        high, wide = pictures.shape[1:3]
        small = [
            cv2.resize(
                cv2.cvtColor(picture, cv2.COLOR_RGB2GRAY),
                (wide // _SMALLER, high // _SMALLER),
                interpolation=cv2.INTER_AREA,
            )
            for picture in pictures
        ]
        people, looked = self._open_people(), 0.0
        for at in range(0, len(small), each):
            here = small[at : at + each + 1]
            moved = list(starmap(own_movement, pairwise(here)))
            picture = np.ascontiguousarray(pictures[at][:, :, ::-1])
            seen = self._faces.faces(picture)
            # People take a tenth of a second to find; once a second is often enough.
            if people and at % _RATE == 0:
                looked = sum(how_large(people.seen(picture)))
            yield Moment(
                first + at / _RATE,
                float(np.mean(moved)) * _RATE if moved else 0.0,
                float(sum(np.sqrt(max(0.0, face.area) / (wide * high)) for face in seen)),
                looked,
            )
