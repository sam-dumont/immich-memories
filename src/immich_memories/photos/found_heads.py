"""Heads in a photo that Immich's face search did not see: turned away, helmeted, far off.

A crop that trusts Immich's faces alone cuts out whoever it missed. The film's own photos say
what a head looks like: the encoder that preparation already runs describes a photo patch by
patch, a dozen photos whose faces Immich did find are the examples, and a linear fit on their
patches marks the heads in the others. Nothing is downloaded, and nothing learned here is kept
after the run or belongs to the app.
"""

from __future__ import annotations

import logging
import math
import statistics
import threading
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from itertools import islice
from typing import TYPE_CHECKING, NamedTuple

import numpy as np

from immich_memories.triage.encoder import PATCH_GRID, TOKEN_DIM
from immich_memories.triage.preprocess import CROP_SIZE, IMAGENET_MEAN, IMAGENET_STD

if TYPE_CHECKING:
    from immich_memories.triage.encoder import DinoEncoder

__all__ = ["Box", "Head", "HeadFinder", "patch_features"]

logger = logging.getLogger(__name__)

# A head as (left, top, right, bottom) shares of its photo.
Box = tuple[float, float, float, float]


class Head(NamedTuple):
    """Where a head is, and how much of the photo it likely covers."""

    box: Box
    area: float


_PATCH = CROP_SIZE // PATCH_GRID
# Photos to learn from. Three already find nine heads in ten, five as many as twenty do.
_FEWEST, _MOST = 5, 15
_RIDGE = 0.03
# How sure a patch has to be, where a known head reads 1 and everything else 0.
_SURE = 0.6
# A photo is read from two distances, its short side this many crops long. From afar a small head is
# a single patch, or half of two; from close by a large one is pieces of hair and ear.
_DISTANCES = (1, 2)
# Squares read at once: a photo has a dozen or two, and a small machine little memory.
_AT_ONCE = 4


@dataclass(frozen=True)
class _HeadLook:
    """The linear fit: how much like a head a patch's features are."""

    centre: np.ndarray
    weights: np.ndarray
    offset: float
    # How wide a face Immich boxes is, for the mark it leaves: hair and helmets make a larger one.
    face_size: float = 1.0

    def __call__(self, features: np.ndarray) -> np.ndarray:
        return (features - self.centre) @ self.weights + self.offset


def patch_features(encoder: DinoEncoder, picture: np.ndarray, closer: int = 1) -> np.ndarray:
    """One feature vector per patch over a whole BGR photo, its short side `closer` crops long.

    The encoder reads squares, so a longer photo is read in overlapping ones and averaged.
    """
    import cv2

    high, wide = picture.shape[:2]
    side = closer * CROP_SIZE
    scale = side / min(high, wide)
    size = [max(side, round(edge * scale / _PATCH) * _PATCH) for edge in (wide, high)]
    small = cv2.resize(picture, (size[0], size[1]), interpolation=cv2.INTER_AREA)
    pixels = cv2.cvtColor(small, cv2.COLOR_BGR2RGB).astype(np.float32) / 255
    pixels = (pixels - IMAGENET_MEAN) / IMAGENET_STD
    corners = [(top, left) for top in _starts(size[1]) for left in _starts(size[0])]
    squares = [
        pixels[top : top + CROP_SIZE, left : left + CROP_SIZE].transpose(2, 0, 1)
        for top, left in corners
    ]
    patches = np.concatenate(
        [
            encoder.embed_with_patches(np.ascontiguousarray(np.stack(squares[n : n + _AT_ONCE])))[1]
            for n in range(0, len(squares), _AT_ONCE)
        ]
    )
    total = np.zeros((size[1] // _PATCH, size[0] // _PATCH, TOKEN_DIM), np.float32)
    for (top, left), read in zip(corners, patches, strict=True):
        row, column = top // _PATCH, left // _PATCH
        total[row : row + PATCH_GRID, column : column + PATCH_GRID] += read.reshape(
            PATCH_GRID, PATCH_GRID, TOKEN_DIM
        )
    # Only the direction is read, so the sum over overlapping squares needs no count.
    return total / np.linalg.norm(total, axis=2, keepdims=True)


def _starts(side: int) -> list[int]:
    """Where the squares over a side start: both ends, and evenly between with no gap."""
    room = side - CROP_SIZE
    steps = max(1, math.ceil(room / (CROP_SIZE / 2)))
    return sorted({round(room * step / steps / _PATCH) * _PATCH for step in range(steps + 1)})


def _where_faces_are(shape: tuple[int, int], faces: Sequence[Box]) -> np.ndarray:
    """1 for each patch whose middle is on a face, a face smaller than a patch having one."""
    rows, columns = shape
    marked = np.zeros(shape, np.float32)
    down, across = (np.arange(rows) + 0.5) / rows, (np.arange(columns) + 0.5) / columns
    for left, top, right, bottom in faces:
        dx = max(0.0, 0.8 / columns - (right - left)) / 2
        dy = max(0.0, 0.8 / rows - (bottom - top)) / 2
        inside = np.ix_(
            (down > top - dy) & (down < bottom + dy), (across > left - dx) & (across < right + dx)
        )
        marked[inside] = 1
    return marked


def _learned(examples: Sequence[tuple[np.ndarray, Sequence[Box]]]) -> _HeadLook | None:
    """The fit over the examples' patches, heads and the rest weighing the same in all."""
    marks = np.concatenate([_where_faces_are(f.shape[:2], faces).ravel() for f, faces in examples])
    heads = float(marks.sum())
    if not heads or heads == len(marks):
        return None
    patches = np.concatenate([features.reshape(-1, TOKEN_DIM) for features, _ in examples])
    weight = np.where(marks > 0, (len(marks) - heads) / heads, 1.0)[:, None]
    total = weight.sum()
    centre = (patches * weight).sum(0) / total
    offset = float((marks[:, None] * weight).sum() / total)
    around = patches - centre
    spread = (around * weight).T @ around / total + _RIDGE * np.eye(TOKEN_DIM)
    toward = (around * weight).T @ (marks - offset) / total
    look = _HeadLook(centre, np.linalg.solve(spread, toward), offset)
    return replace(look, face_size=_face_size(look, examples))


def _face_size(look: _HeadLook, examples: Sequence[tuple[np.ndarray, Sequence[Box]]]) -> float:
    """The width of a known face over that of its mark, in the middle of the examples."""
    shares = []
    for features, faces in examples:
        marks = _heads(look(features))
        for face in faces:
            own = [mark.area for mark, _ in marks if _overlap(mark.box, face)]
            if own:
                shares.append(_area(face) / max(own))
    return math.sqrt(statistics.median(shares)) if shares else 1.0


def _area(box: Box) -> float:
    return (box[2] - box[0]) * (box[3] - box[1])


def _heads(likeness: np.ndarray, face_size: float = 1.0) -> list[tuple[Head, float]]:
    """The heads a photo's likeness map shows, each the size Immich's box would have, with the
    patches it covers."""
    import cv2

    rows, columns = likeness.shape
    marked = (likeness > _SURE).astype(np.uint8)
    count, _, stats, _ = cv2.connectedComponentsWithStats(marked, connectivity=8)
    found: list[tuple[Head, float]] = []
    for x, y, wide, high, patches in stats[1:count].tolist():
        # Of a head smaller than a patch, the mark only says which patch it is in.
        across, down = (max(1.0, side * face_size) for side in (wide, high))
        left, top = x + (wide - across) / 2, y + (high - down) / 2
        # Two people side by side make one mark: heads are about as wide as they are high.
        side_by_side = max(1, int(across // down))
        step, covers = across / side_by_side, patches / side_by_side
        found += [
            (
                Head(
                    (
                        (left + step * n) / columns,
                        top / rows,
                        (left + step * (n + 1)) / columns,
                        (top + down) / rows,
                    ),
                    covers * face_size**2 / (columns * rows),
                ),
                covers,
            )
            for n in range(side_by_side)
        ]
    return found


def _marked(looks: Sequence[_HeadLook], readings: Sequence[np.ndarray]) -> tuple[Head, ...]:
    """The heads of a photo read from every distance."""
    return _seen_best(
        row
        for look, features in zip(looks, readings, strict=True)
        for row in _heads(look(features), look.face_size)
    )


def _seen_best(readings: Iterable[tuple[Head, float]]) -> tuple[Head, ...]:
    """Every head once, as the reading saw it in which it covers the most patches."""
    kept: list[Head] = []
    for head, _ in sorted(readings, key=lambda row: -row[1]):
        if any(_overlap(head.box, other.box) for other in kept):
            continue
        kept.append(head)
    return tuple(kept)


def _overlap(one: Box, other: Box) -> bool:
    return min(one[2], other[2]) > max(one[0], other[0]) and min(one[3], other[3]) > max(
        one[1], other[1]
    )


class HeadFinder:
    """Learns once, from the film's own photos, and looks at each photo at most once."""

    def __init__(
        self,
        encoder: DinoEncoder,
        examples: Callable[[], Iterable[tuple[str, np.ndarray, Sequence[Box]]]],
    ) -> None:
        self._encoder = encoder
        self._examples = examples
        self._looks: tuple[_HeadLook, ...] = ()
        self._learned = False
        self._found: dict[str, tuple[Head, ...] | None] = {}
        self._lock = threading.Lock()

    def heads(
        self, key: str, picture: Callable[[], np.ndarray | None], faces: Sequence[Box]
    ) -> tuple[Head, ...] | None:
        """The heads no known face covers, or None when this film can't teach what one is."""
        with self._lock:
            if not self._learned:
                self._learned = True
                self._looks = self._learn()
            if key not in self._found:
                self._found[key] = self._read(picture)
            found = self._found[key]
        if found is None:
            return None
        return tuple(head for head in found if not any(_overlap(head.box, face) for face in faces))

    def _read(self, picture: Callable[[], np.ndarray | None]) -> tuple[Head, ...] | None:
        pixels = picture() if self._looks else None
        if pixels is None:
            return None
        return _marked(self._looks, self._readings(pixels))

    def _readings(self, pixels: np.ndarray) -> list[np.ndarray]:
        return [patch_features(self._encoder, pixels, closer) for closer in _DISTANCES]

    def _learn(self) -> tuple[_HeadLook, ...]:
        """How a head looks from each distance; nothing when too few photos can teach it.

        The photos it learns from are marked at once: the film asks for them too.
        """
        examples: list[tuple[str, list[np.ndarray], Sequence[Box]]] = []
        unread = 0
        for key, pixels, faces in islice(self._examples(), _MOST):
            try:
                examples.append((key, self._readings(pixels), faces))
            except Exception:  # WHY: one photo less to learn from, never the whole search
                unread += 1
                logger.debug("An example could not be encoded", exc_info=True)
        if unread:
            logger.warning("The encoder could not read %d photo(s) with faces", unread)
        if len(examples) < _FEWEST:
            logger.info(
                "Heads Immich missed aren't looked for: %d photos with faces, %d needed",
                len(examples),
                _FEWEST,
            )
            return ()
        looks = [
            _learned([(readings[n], faces) for _, readings, faces in examples])
            for n in range(len(_DISTANCES))
        ]
        known = tuple(look for look in looks if look)
        if len(known) < len(looks):
            return ()
        self._found |= {key: _marked(known, readings) for key, readings, _ in examples}
        return known
