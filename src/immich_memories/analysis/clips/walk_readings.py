"""Who walks through a video, read once and kept with the video's other measurements.

The video is read by byte range from the playback, a few pictures a second, and at the same moments
whichever piece of it a film shows: the outline model says who is on them and where, the face
detector which way they look. The one the video is about is followed through it, and how the ground
goes by under them is kept too.

It runs on any processor. Without the outline model there is nothing to read, and the film is what
it would have been.
"""

from __future__ import annotations

import base64
import logging
import struct
import subprocess
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol, SupportsFloat

import cv2
import httpx
import numpy as np
from sqlalchemy.exc import SQLAlchemyError

from immich_memories.analysis.clips.bound_sample import source_metadata_digest
from immich_memories.analysis.clips.ground_passing import (
    GROUND_RATE,
    GroundPassing,
    ground_passing,
)
from immich_memories.analysis.clips.scene_streams import goes_by
from immich_memories.analysis.clips.walks import Somebody, Walk, followed, step_shape
from immich_memories.api.access_clients import AccountReadFailed
from immich_memories.api.immich import ImmichAPIError
from immich_memories.processing.playback_keyframes import PlaybackIndex
from immich_memories.store.cut_measurements import PendingMeasurements, banked_motion_residuals

if TYPE_CHECKING:
    from immich_memories.api.models import Asset
    from immich_memories.db import Store
    from immich_memories.photos.face_detector import SeenFace

__all__ = ["Eyes", "WalkReading", "WalkReadings", "WalkedVideo", "second_of"]

logger = logging.getLogger(__name__)

_RATE = 7.5
_WIDTH = 540
_PRODUCER = "walk-v1@7.5-540-ground30"
# A longer video is read for so many seconds around what the film shows of it: every one takes
# processor time and memory.
_LONGEST = 30.0
# Seconds around a moment the scene goes by at in which somebody is looked for as well.
_NEAR = 1.7
# How sure the outline model has to be for somebody to be looked at.
_SURE = 0.25
_OUTLINE = 64
# The ground is looked at on pictures this wide, so many seconds of them at a time.
_GROUND_WIDTH, _PIECE = 270, 4.0
_STEP = (80, 64)

People = tuple[np.ndarray, np.ndarray, np.ndarray]


class Eyes(Protocol):
    """What looks at a picture: `key` names the models, for what is kept."""

    @property
    def key(self) -> str: ...

    def people(self, picture: np.ndarray) -> People:
        """Of an RGB picture, as `photos.body_outlines.Seen`."""
        ...

    def faces(self, picture: np.ndarray) -> Sequence[SeenFace]:
        """Of an RGB picture."""
        ...


@dataclass(frozen=True, slots=True)
class WalkedVideo:
    """A video of the film: `window` is what the film shows of it, `seconds` how long it is."""

    asset: Asset
    window: tuple[float, float]
    seconds: float

    @property
    def read(self) -> tuple[float, float]:
        """The seconds that are read. They start on a whole sample of the video, so that no moment
        of it looks different to a film that shows another piece."""
        middle = sum(self.window) / 2
        first = max(0.0, min(middle - _LONGEST / 2, self.seconds - _LONGEST))
        start = int(first * _RATE) / _RATE
        return start, min(self.seconds, start + _LONGEST)


@dataclass(frozen=True, slots=True, eq=False)
class WalkReading:
    """`walk` starts `start` seconds into the video, and so does `ground`: how it goes by under
    them. `outlines` has their outline inside their box for each sample."""

    start: float
    aspect: float
    walk: Walk
    outlines: tuple[np.ndarray | None, ...]
    ground: GroundPassing


class WalkReadings:
    """Reads a film's videos when somebody asks, each once.

    ``read(asset_id, start, length)`` answers a byte range of the playback with its full size.
    ``open_eyes`` opens the models at the first video that has to be read, or says None."""

    def __init__(
        self,
        store: Store,
        read: Callable[[str, int, int], tuple[bytes, int]],
        open_eyes: Callable[[], Eyes | None],
    ) -> None:
        self._store, self._read, self._open_eyes = store, read, open_eyes
        self._pending = PendingMeasurements(store)
        self._known: dict[str, WalkReading | None] = {}
        self._eyes: Eyes | None = None
        self._opened = False
        self._unread = 0

    @property
    def eyes(self) -> Eyes | None:
        if not self._opened:
            self._eyes, self._opened = self._open_eyes(), True
        return self._eyes

    def __call__(self, video: WalkedVideo) -> WalkReading | None:
        """Who walks through it; None when it can't be read."""
        key = video.asset.id
        if key not in self._known:
            self._known[key] = self._banked(video) or self._measured(video)
        return self._known[key]

    def flush(self) -> None:
        """Keep what was read and not written yet, and say how many videos couldn't be read."""
        if self._unread:
            logger.warning(
                "%d video(s) could not be read for somebody walking on; they are cut as they were",
                self._unread,
            )
            self._unread = 0
        try:
            self._pending.flush()
        except SQLAlchemyError as error:
            logger.warning(
                "Who walks through the film's videos was not saved (%s); the next film reads them"
                " again",
                type(error).__name__,
            )

    def _measured(self, video: WalkedVideo) -> WalkReading | None:
        if self.eyes is None:
            return None
        start, end = video.read
        frames = self._pictures(video, start, end, _RATE, _WIDTH)
        if frames is None:
            return None
        walk, outlines = _walk(frames, self.eyes)
        ground = self._ground(video, walk)
        if ground is None:
            return None
        reading = WalkReading(start, frames.shape[2] / frames.shape[1], walk, outlines, ground)
        self._keep(video, reading)
        return reading

    def _ground(self, video: WalkedVideo, walk: Walk) -> GroundPassing | None:
        """Under them for as long as they are seen, a few seconds of pictures at a time: so many a
        second would not fit into memory together."""
        start, end = video.read
        steps = np.full((round((end - start) * GROUND_RATE), 2), np.nan, np.float16)
        for first in range(0, len(steps), round(_PIECE * GROUND_RATE)):
            last = min(len(steps), first + round(_PIECE * GROUND_RATE))
            boxes = _boxes(walk, np.arange(first, last + 1) * _RATE / GROUND_RATE)
            if not np.isfinite(boxes).any():
                continue
            # One more picture, for the step into the next piece.
            since, until = (start + n / GROUND_RATE for n in (first, last + 1))
            frames = self._pictures(video, since, until, GROUND_RATE, _GROUND_WIDTH)
            if frames is None:
                return None
            found = ground_passing(frames[: len(boxes)], boxes[: len(frames)])
            steps[first : first + len(found)] = found
        return GroundPassing(steps)

    def _pictures(
        self, video: WalkedVideo, start: float, end: float, rate: float, width: int
    ) -> np.ndarray | None:
        try:
            with tempfile.TemporaryDirectory(prefix="editorial-walk-") as directory:
                index = PlaybackIndex(lambda at, size: self._read(video.asset.id, at, size))
                return index.pictures(start, end, rate=rate, width=width, workdir=Path(directory))
        except (
            AccountReadFailed,
            ImmichAPIError,
            httpx.HTTPError,
            OSError,
            ValueError,
            struct.error,
            subprocess.SubprocessError,
        ) as error:
            # WHY: a join only replaces a straight cut the film has anyway.
            logger.debug("Could not read a video for who walks there: %s", type(error).__name__)
            self._unread += 1
            return None

    def _producer(self) -> str | None:
        return None if self.eyes is None else f"{_PRODUCER}|{self.eyes.key}"

    def _banked(self, video: WalkedVideo) -> WalkReading | None:
        producer = self._producer()
        if producer is None:
            return None
        digests = {video.asset.id: source_metadata_digest(video.asset)}
        row = banked_motion_residuals(self._store, digests, producer).get(video.asset.id)
        # Another film may show another part of the same video.
        if row is None or row.get("read") != _rounded(video.read):
            return None
        try:
            return _from_row(row)
        except (KeyError, TypeError, ValueError):
            return None

    def _keep(self, video: WalkedVideo, reading: WalkReading) -> None:
        producer = self._producer()
        if producer is not None:
            self._pending.motion_residual(
                asset_id=video.asset.id,
                producer=producer,
                source_digest=source_metadata_digest(video.asset),
                measured={"read": _rounded(video.read)} | _as_row(reading),
            )


def _walk(frames: np.ndarray, eyes: Eyes) -> tuple[Walk, tuple[np.ndarray | None, ...]]:
    """Who walks there, and their outline inside their box at each sample."""
    high, wide = frames.shape[1:3]
    outlines: dict[int, np.ndarray] = {}
    pictures: list[list[Somebody]] = []
    # The models take nearly all of the time, and nobody walks on where the scene stands still.
    reach = round(_NEAR * _RATE)
    goes = np.flatnonzero(goes_by(frames, _RATE))
    for index, frame in enumerate(frames):
        people: list[Somebody] = []
        pictures.append(people)
        if not len(goes) or np.abs(goes - index).min() > reach:
            continue
        faces = eyes.faces(frame)
        for sure, box, outline in _everybody(eyes.people(frame)):
            step = step_shape(outline, box, wide / high)
            one = Somebody(sure, box, step, _looks(box, faces, (wide, high)))
            outlines[id(one)] = _inside(outline, box)
            people.append(one)
    walk = followed(pictures, _RATE)
    return walk, tuple(None if one is None else outlines[id(one)] for one in walk.seen)


def _boxes(walk: Walk, samples: np.ndarray) -> np.ndarray:
    """Their boxes at these places between the samples, not a number a sample or more away from
    where they are seen."""
    known = np.array([n for n, one in enumerate(walk.seen) if one is not None], np.float64)
    if not len(known):
        return np.full((len(samples), 4), np.nan)
    sides = np.array([one.box for one in walk.seen if one is not None]).T
    boxes = np.stack([np.interp(samples, known, side) for side in sides], 1)
    away = np.abs(samples[:, None] - known).min(1)
    boxes[away >= 1] = np.nan
    return boxes


def second_of(reading: WalkReading, sample: int) -> float:
    """The second of the video a sample is at."""
    return reading.start + sample / _RATE


def _everybody(people: People) -> list[tuple[float, np.ndarray, np.ndarray]]:
    scores, boxes, masks = people
    found = []
    for row in np.flatnonzero(scores >= _SURE):
        x, y, wide, high = boxes[row]
        if wide > 0 and high > 0:
            box = np.array([x - wide / 2, y - high / 2, x + wide / 2, y + high / 2], np.float64)
            found.append((float(scores[row]), box, masks[row]))
    return found


def _looks(box: np.ndarray, faces: Sequence[SeenFace], size: tuple[int, int]) -> float | None:
    """Where the nose is between the eyes of the face on this body, in widths of the face."""
    for face in faces:
        across = (face.left + face.right) / 2 / size[0]
        down = (face.top + face.bottom) / 2 / size[1]
        upper = box[1] - 0.02 <= down <= (box[1] + box[3]) / 2
        if box[0] <= across <= box[2] and upper:
            (left, _), (right, _) = face.eyes
            return (face.nose[0] - (left + right) / 2) / max(1.0, face.right - face.left)
    return None


def _inside(outline: np.ndarray, box: np.ndarray) -> np.ndarray:
    """How sure each spot of the box is theirs, from what the model says for the whole picture."""
    sure = 1 / (1 + np.exp(-np.clip(outline.astype(np.float32), -9, 9)))
    rows, columns = outline.shape
    left, top, right, bottom = box
    across, down = _OUTLINE / ((right - left) * columns), _OUTLINE / ((bottom - top) * rows)
    move = np.array([[across, 0, -left * columns * across], [0, down, -top * rows * down]])
    return cv2.warpAffine(sure, move, (_OUTLINE, _OUTLINE))


def _rounded(values: Sequence[SupportsFloat]) -> list[float]:
    return [round(float(value), 3) for value in values]


def _text(data: bytes) -> str:
    return base64.b64encode(data).decode()


def _as_row(reading: WalkReading) -> dict[str, Any]:
    people = [
        None
        if one is None or outline is None
        else {
            "sure": round(one.sure, 3),
            "box": [round(float(side), 5) for side in one.box],
            "looks": None if one.looks is None else round(one.looks, 3),
            "step": _text(np.packbits(one.step).tobytes()),
            "outline": _text(np.packbits(outline > 0.5).tobytes()),
        }
        for one, outline in zip(reading.walk.seen, reading.outlines, strict=True)
    ]
    return {
        "start": reading.start,
        "aspect": reading.aspect,
        "people": people,
        "beside": {str(n): round(high, 3) for n, high in reading.walk.beside.items()},
        "ground": _text(reading.ground.steps.astype("<f2").tobytes()),
    }


def _from_row(row: Mapping[str, Any]) -> WalkReading:
    people: list[Somebody | None] = []
    outlines: list[np.ndarray | None] = []
    for one in row["people"]:
        if one is None:
            people.append(None)
            outlines.append(None)
            continue
        step = _bits(one["step"], _STEP).astype(bool)
        people.append(Somebody(one["sure"], np.array(one["box"]), step, one["looks"]))
        outlines.append(_bits(one["outline"], (_OUTLINE, _OUTLINE)).astype(np.float32))
    beside = {int(sample): high for sample, high in row["beside"].items()}
    walk = Walk(_RATE, tuple(people), beside)
    return WalkReading(
        row["start"],
        row["aspect"],
        walk,
        tuple(outlines),
        GroundPassing(np.frombuffer(base64.b64decode(row["ground"]), "<f2").reshape(-1, 2)),
    )


def _bits(text: str, shape: tuple[int, int]) -> np.ndarray:
    return np.unpackbits(np.frombuffer(base64.b64decode(text), np.uint8)).reshape(shape)
