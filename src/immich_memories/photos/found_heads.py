"""Heads in a photo that Immich's face search did not see: turned away, helmeted, far off.

A crop that trusts Immich's faces alone cuts out whoever it missed. The film's own photos say
what a head looks like: the encoder that preparation already runs describes a photo patch by
patch, a dozen photos whose faces Immich did find are the examples, and a linear fit on their
patches marks the heads in the others. Nothing is downloaded, and what is learned goes when the
film is made. The heads found are kept, so a photo is searched once, whatever films it is in.
"""

from __future__ import annotations

import hashlib
import logging
import math
import statistics
import threading
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, NamedTuple, Protocol

import numpy as np

from immich_memories.analysis.facts.framing_target import Surroundings
from immich_memories.photos.main_outline import Outline, main_outline, main_thing, whole_heads
from immich_memories.photos.surroundings import surroundings
from immich_memories.triage.encoder import PATCH_GRID, TOKEN_DIM
from immich_memories.triage.preprocess import CROP_SIZE, IMAGENET_MEAN, IMAGENET_STD

if TYPE_CHECKING:
    from immich_memories.triage.encoder import DinoEncoder

__all__ = [
    "Box",
    "Example",
    "Head",
    "HeadFinder",
    "HeadLook",
    "PatchReading",
    "SavedHeads",
    "Seen",
]

logger = logging.getLogger(__name__)

# A head as (left, top, right, bottom) shares of its photo.
Box = tuple[float, float, float, float]


class Head(NamedTuple):
    """Where a head is, and how much of the photo it likely covers."""

    box: Box
    area: float


class Seen(NamedTuple):
    """What a photo shows: its heads, how far its main person reaches where that can be told, and
    where the rest of it has something to see. No heads at all (None) is that nobody could look."""

    heads: tuple[Head, ...] | None = ()
    outline: Outline | None = None
    surroundings: Surroundings = Surroundings()
    # Its faces and heads with the hair or hat above them, and the thing it was taken of.
    whole_heads: tuple[Box, ...] = ()
    thing: Box | None = None


# Part of what saved heads were found with: change it whenever the finder would see something else on
# the same photo, and every saved one is looked for again.
FINDER = "7"

_PATCH = CROP_SIZE // PATCH_GRID
# Photos to learn from. Three already find nine heads in ten, five as many as twenty do.
_FEWEST, _MOST = 5, 15
_RIDGE = 0.03
# How sure a patch has to be, where a known head reads 1 and everything else 0.
_SURE = 0.6
# A photo is read from two distances, its short side this many crops long. From afar a small head is
# a single patch, or half of two; from close by a large one is pieces of hair and ear.
_DISTANCES = (1, 2)
# Patches at a square's edge, which it reads without what lies beyond.
_EDGE = 2
# Squares read at once: a small machine has little memory.
_AT_ONCE = 4


@dataclass(frozen=True)
class HeadLook:
    """The linear fit: how much like a head a patch's features are."""

    centre: np.ndarray
    weights: np.ndarray
    offset: float
    # How wide a face Immich boxes is, for the mark it leaves: hair and helmets make a larger one.
    face_size: float = 1.0

    def __call__(self, features: np.ndarray) -> np.ndarray:
        return (features - self.centre) @ self.weights + self.offset


class PatchReading:
    """A whole BGR photo read from one distance, one feature vector per patch.

    The encoder reads squares, so a longer photo is read in as few as cover it, and averaged where
    they overlap. A head on the seam of two squares reads as pieces of one, so wherever a first
    look sees a head nobody knew, the squares between are read as well.
    """

    def __init__(self, encoder: DinoEncoder, picture: np.ndarray, closer: int = 1) -> None:
        import cv2

        self._encoder = encoder
        high, wide = picture.shape[:2]
        side = closer * CROP_SIZE
        scale = side / min(high, wide)
        size = [max(side, round(edge * scale / _PATCH) * _PATCH) for edge in (wide, high)]
        small = cv2.resize(picture, (size[0], size[1]), interpolation=cv2.INTER_AREA)
        pixels = cv2.cvtColor(small, cv2.COLOR_BGR2RGB).astype(np.float32) / 255
        self._pixels = (pixels - IMAGENET_MEAN) / IMAGENET_STD
        self._total = np.zeros((size[1] // _PATCH, size[0] // _PATCH, TOKEN_DIM), np.float32)
        self._read = self._squares()
        self._add(self._read)

    @property
    def features(self) -> np.ndarray:
        # Only the direction is read, so the sum over overlapping squares needs no count.
        return self._total / np.linalg.norm(self._total, axis=2, keepdims=True)

    def look_again(self, look: HeadLook, faces: Sequence[Box]) -> None:
        """Read the squares between as well, around every head that is none of the known faces."""
        unknown = look(self.features) > _SURE
        rows, columns = unknown.shape
        for left, top, right, bottom in faces:
            # Hair, a helmet and a chin reach further than the face does.
            across, down = (right - left) / 2, (bottom - top) / 2
            unknown[
                max(0, math.floor((top - down) * rows)) : math.ceil((bottom + down) * rows),
                max(0, math.floor((left - across) * columns)) : math.ceil(
                    (right + across) * columns
                ),
            ] = False
        self._add(
            [
                (top, left)
                for top, left in self._squares(between=True)
                if (top, left) not in self._read and unknown[_well_inside(top, left)].any()
            ]
        )

    def _squares(self, *, between: bool = False) -> list[tuple[int, int]]:
        high, wide = self._pixels.shape[:2]
        return [(top, left) for top in _starts(high, between) for left in _starts(wide, between)]

    def _add(self, corners: Sequence[tuple[int, int]]) -> None:
        for n in range(0, len(corners), _AT_ONCE):
            some = corners[n : n + _AT_ONCE]
            squares = [
                self._pixels[top : top + CROP_SIZE, left : left + CROP_SIZE].transpose(2, 0, 1)
                for top, left in some
            ]
            patches = self._encoder.embed_with_patches(np.ascontiguousarray(np.stack(squares)))[1]
            for (top, left), read in zip(some, patches, strict=True):
                row, column = top // _PATCH, left // _PATCH
                self._total[row : row + PATCH_GRID, column : column + PATCH_GRID] += read.reshape(
                    PATCH_GRID, PATCH_GRID, TOKEN_DIM
                )


def _well_inside(top: int, left: int) -> tuple[slice, slice]:
    """The patches a square reads with something around them, which its edge doesn't cut."""
    row, column = top // _PATCH, left // _PATCH
    return (
        slice(row + _EDGE, row + PATCH_GRID - _EDGE),
        slice(column + _EDGE, column + PATCH_GRID - _EDGE),
    )


def _starts(side: int, between: bool = False) -> list[int]:
    """Where the squares over a side start: both ends, and evenly between with no gap."""
    room = side - CROP_SIZE
    steps = max(1, math.ceil(room / (CROP_SIZE / 2 if between else CROP_SIZE)))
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


def _learned(examples: Sequence[tuple[np.ndarray, Sequence[Box]]]) -> HeadLook | None:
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
    look = HeadLook(centre, np.linalg.solve(spread, toward), offset)
    return replace(look, face_size=_face_size(look, examples))


def _face_size(look: HeadLook, examples: Sequence[tuple[np.ndarray, Sequence[Box]]]) -> float:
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


def _marked(
    looks: Sequence[HeadLook], readings: Sequence[PatchReading], faces: Sequence[Box]
) -> tuple[Head, ...]:
    """The heads of a photo, from every distance it was read from."""
    for look, reading in zip(looks, readings, strict=True):
        reading.look_again(look, faces)
    return _seen_best(
        row
        for look, reading in zip(looks, readings, strict=True)
        for row in _heads(look(reading.features), look.face_size)
    )


def _seen(
    looks: Sequence[HeadLook], readings: Sequence[PatchReading], faces: Sequence[Box]
) -> Seen:
    heads = _marked(looks, readings, faces)
    boxes = {face: _area(face) for face in faces}
    boxes |= {h.box: h.area for h in heads if not any(_overlap(h.box, face) for face in faces)}
    around = surroundings(readings[0].features)
    if not boxes:
        return Seen(heads, surroundings=around, thing=main_thing(readings[0].features))
    main = max(boxes, key=boxes.__getitem__)
    others = [box for box in boxes if box != main]
    features = readings[0].features
    return Seen(
        heads,
        main_outline(features, main, others),
        around,
        whole_heads(features, [*boxes]),
        main_thing(features, [*boxes]),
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


class Example(NamedTuple):
    """A photo with faces Immich knows; its pixels are read when they are needed, and let go."""

    asset_id: str
    picture: Callable[[], np.ndarray | None]
    faces: Sequence[Box]


class SavedHeads(Protocol):
    """What earlier films found, by photo: the picture that was read, and what it shows."""

    def found(self, finder: str, asset_ids: Sequence[str], /) -> Mapping[str, tuple[str, Seen]]: ...

    def keep(self, finder: str, asset_id: str, picture: str, seen: Seen, /) -> None: ...


class HeadFinder:
    """Learns once, from the film's own photos, and searches a photo once, whatever its films.

    What a head looks like is learned anew for each film that has photos to search: learned from
    other pictures, it misses half the heads. It costs little, since the photos it learns from are
    first of all those that have to be searched themselves."""

    def __init__(
        self,
        encoder: DinoEncoder,
        examples: Callable[[], Iterable[Example]],
        saved: SavedHeads | None = None,
    ) -> None:
        self._encoder = encoder
        self._examples = examples
        self._saved = saved
        self._finder = f"{FINDER}:{encoder.key}"
        self._looks: tuple[HeadLook, ...] | None = None
        self._found: dict[str, Seen | None] = {}
        # Photos read from afar only, for their subject, until the film looks for heads on them.
        self._from_afar: dict[str, tuple[str, PatchReading]] = {}
        self._lock = threading.Lock()

    def look(
        self,
        asset_id: str,
        picture: Callable[[], np.ndarray | None],
        faces: Sequence[Box],
        *,
        frame: str = "",
    ) -> Seen | None:
        """The heads no known face covers, the main person's outline and what is around them.

        Only the last when this film can't teach what a head is; None without a picture.

        ``frame`` names a still of a video, which isn't the picture its asset id stands for.
        """
        key = f"{asset_id}:{frame}" if frame else asset_id
        with self._lock:
            if key not in self._found:
                self._found[key] = self._look_at(asset_id, picture, faces, frame=bool(frame))
            seen = self._found[key]
        if seen is None or seen.heads is None:
            return seen
        return seen._replace(
            heads=tuple(
                head for head in seen.heads if not any(_overlap(head.box, face) for face in faces)
            )
        )

    def thing(self, asset_id: str, picture: Callable[[], np.ndarray | None]) -> Box | None:
        """What a photo without faces was taken of. Nothing has to be learned for that, so a photo
        no film searched yet is read from afar, once: neither its heads nor its next film need that
        again."""
        pixels = picture()
        if pixels is None:
            return None
        digest = _digest(pixels)
        with self._lock:
            read, seen = self._earlier([asset_id]).get(asset_id, ("", Seen()))
            if read == digest:
                return seen.thing
            reading = self._afar(asset_id, digest, pixels)
            self._from_afar[asset_id] = (digest, reading)
            features = reading.features
            of = Seen(None, surroundings=surroundings(features), thing=main_thing(features))
            return self._keep(asset_id, digest, of).thing

    def _afar(self, asset_id: str, digest: str, pixels: np.ndarray) -> PatchReading:
        """The photo read from afar, as it was before if it is the same picture still."""
        read, reading = self._from_afar.pop(asset_id, ("", None))
        if reading is None or read != digest:
            return PatchReading(self._encoder, pixels)
        return reading

    def _look_at(
        self,
        asset_id: str,
        picture: Callable[[], np.ndarray | None],
        faces: Sequence[Box],
        *,
        frame: bool,
    ) -> Seen | None:
        pixels = picture()
        if pixels is None:
            return None
        digest = _digest(pixels)
        if not frame:
            read, seen = self._searched([asset_id]).get(asset_id, ("", Seen()))
            if read == digest:
                return seen
        if self._looks is None:
            self._looks = self._learn()
        if not frame and asset_id in self._found:  # one of those it just learned from
            return self._found[asset_id]
        afar = (
            PatchReading(self._encoder, pixels) if frame else self._afar(asset_id, digest, pixels)
        )
        if not self._looks:
            # Not kept: the next film with this photo may well know what a head is.
            features = afar.features
            around = surroundings(features)
            crowned = whole_heads(features, faces) if faces else ()
            return Seen(None, None, around, crowned, main_thing(features, faces))
        seen = _seen(self._looks, [afar, *self._closer(pixels)], faces)
        return seen if frame else self._keep(asset_id, digest, seen)

    def _earlier(self, asset_ids: Sequence[str]) -> Mapping[str, tuple[str, Seen]]:
        return {} if self._saved is None else self._saved.found(self._finder, asset_ids)

    def _searched(self, asset_ids: Sequence[str]) -> Mapping[str, tuple[str, Seen]]:
        """Those whose heads were looked for; of the others only the subject is known."""
        earlier = self._earlier(asset_ids)
        return {key: row for key, row in earlier.items() if row[1].heads is not None}

    def _keep(self, asset_id: str, picture: str, seen: Seen) -> Seen:
        if self._saved is not None:
            self._saved.keep(self._finder, asset_id, picture, seen)
        return seen

    def _closer(self, pixels: np.ndarray) -> list[PatchReading]:
        return [PatchReading(self._encoder, pixels, closer) for closer in _DISTANCES[1:]]

    def _learn(self) -> tuple[HeadLook, ...]:
        """How a head looks from each distance; nothing when too few photos can teach it.

        The photos it learns from are marked at once: the film asks for them too.
        """
        examples = list(self._examples())
        searched = self._searched([example.asset_id for example in examples])
        # Those no film searched yet have to be read anyway; the others only make up the number.
        examples.sort(key=lambda example: example.asset_id in searched)
        read: list[tuple[Example, str, list[PatchReading]]] = []
        unread = 0
        for example in examples:
            if len(read) >= (_FEWEST if example.asset_id in searched else _MOST):
                break
            pixels = example.picture()
            if pixels is None:
                continue
            try:
                digest = _digest(pixels)
                afar = self._afar(example.asset_id, digest, pixels)
                read.append((example, digest, [afar, *self._closer(pixels)]))
            except Exception:  # WHY: one photo less to learn from, never the whole search
                unread += 1
                logger.debug("An example could not be encoded", exc_info=True)
        if unread:
            logger.warning("The encoder could not read %d photo(s) with faces", unread)
        if len(read) < _FEWEST:
            logger.info(
                "Heads Immich missed aren't looked for: %d photos with faces, %d needed",
                len(read),
                _FEWEST,
            )
            return ()
        looks = [
            _learned([(readings[n].features, example.faces) for example, _, readings in read])
            for n in range(len(_DISTANCES))
        ]
        known = tuple(look for look in looks if look)
        if len(known) < len(looks):
            return ()
        for example, picture, readings in read:
            if example.asset_id not in searched:
                seen = _seen(known, readings, example.faces)
                self._found[example.asset_id] = self._keep(example.asset_id, picture, seen)
        return known


def _digest(pixels: np.ndarray) -> str:
    return hashlib.sha256(repr(pixels.shape).encode() + pixels.tobytes()).hexdigest()
