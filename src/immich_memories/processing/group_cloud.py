"""The cloud: the photo draws back to a framed print, and the others come up around it.

They are whole pictures with white edges, nearer and further away. Everything stands still, then
the photo comes forward again. The arrangement is the one of many that hides and cuts the fewest
faces, and the least of the pictures without any.
"""

from __future__ import annotations

import math
import random
from collections.abc import Sequence
from dataclasses import dataclass

from immich_memories.analysis.facts.subject_framing import FaceBox
from immich_memories.processing.group_curves import (
    FRAME,
    Move,
    arrivals,
    between,
    curve,
)
from immich_memories.processing.group_grids import SQUARE, UPRIGHT, WIDE, frame_of
from immich_memories.processing.group_leans import own_lean, swung
from immich_memories.processing.group_scene import (
    LEAST_SEEN_CUT,
    Crop,
    FacesCut,
    Ground,
    GroupMoments,
    MainPicture,
    Moment,
    Place,
    Pose,
    ScenePicture,
    Shadow,
    main_faces,
    placed,
)

__all__ = ["cloud"]

# Edges, corners and shadows were drawn on prints this long on their long side.
_LONG, _LONG_PRINT = 900.0, 2300.0
_EDGE, _EDGE_PRINT, _ROUND, _ROUND_PRINT = 12.0, 24.0, 26.0, 56.0
_SOFT, _DARK = 40.0, 0.35
# Everything comes this much nearer while the others arrive, and more when the photo comes back.
_NEARER, _FLIES_BY = 0.2, 0.4
_SPREAD = 0.8
_TRIES = 900
_BACK = 30 * FRAME
_MELTS = 0.93
# What has to be seen of a picture without a face.
_MIDDLE = FaceBox(0.2, 0.2, 0.8, 0.8, named=False)


@dataclass(frozen=True, slots=True)
class _Room:
    """How large the prints are on a film of one shape, and how far around they hang. In pixels of
    a screen whose short side is 1080: the width of the photo as a print, upright and wide, how far
    under the middle it is, the width of another one at the distance 1, how much wider a wide one
    is, and how far they hang to the sides, and up and down: a share of so many pixels."""

    print: float
    print_wide: float
    lower: float
    other: float
    wider: float
    across: tuple[float, float]
    down: tuple[float, float]

    def photo(self, aspect: float) -> float:
        return self.print_wide if aspect > 1 else self.print


_ROOMS = {
    UPRIGHT: _Room(480.0, 480.0, 20.0, 470.0 * 0.86, 1.2, (1.05, 380), (1.36, 500)),
    WIDE: _Room(400.0, 640.0, 0.0, 340.0, 1.4, (1.36, 530), (1.05, 330)),
    SQUARE: _Room(340.0, 470.0, 0.0, 290.0, 1.3, (1.05, 385), (1.05, 367)),
}


@dataclass(frozen=True, slots=True)
class _Spot:
    """Where a print hangs, from the middle of the screen, how far away, and its lean: a share of
    the cloud's."""

    x: float
    y: float
    depth: float
    lean: float


@dataclass(frozen=True, slots=True)
class _Print:
    index: int
    aspect: float
    spot: _Spot
    comes: Move
    rises: float


@dataclass(frozen=True, slots=True)
class _Cloud:
    canvas: tuple[float, float]
    aspect: float
    tilt: float
    prints: tuple[_Print, ...]
    photo: MainPicture
    out: Move
    back: Move
    nearer: Move
    seconds: float

    @property
    def grounds(self) -> tuple[Ground, ...]:
        return (Ground(self.photo.index),)

    @property
    def places(self) -> tuple[Place, ...]:
        return placed(self.at(self.stands[0]).poses)

    @property
    def stands(self) -> tuple[float, float]:
        return max(row.comes.end for row in self.prints), self.back.start

    @property
    def alone(self) -> tuple[float, float]:
        return self.back.end, math.inf

    @property
    def _room(self) -> _Room:
        return _ROOMS[frame_of(self.canvas)]

    def at(self, t: float) -> Moment:
        coming_back = t >= self.back.start
        # Its slow move goes on as it draws back, and another is under way as it comes forward.
        since = self.back.start
        if coming_back:
            photo = self.photo.from_whole.alone(t - since, self.seconds - since)
        else:
            photo = self.photo.alone(t, self.out.end)
        if t <= self.out.start or t >= self.back.end:
            return Moment((), alone=1.0, photo=photo)
        near = min(1.0, self.back.at(t)) if coming_back else 1 - min(1.0, self.out.at(t))
        gone = near if coming_back else 0.0
        camera = _NEARER * self.nearer.at(t) + _FLIES_BY * gone
        far_first = sorted(self.prints, key=lambda row: -row.spot.depth)
        poses = [self._print(row, camera, gone, t) for row in far_first if row.comes.at(t) > 0]
        poses.append(self._photo(near, photo))
        return Moment(
            tuple(poses), alone=min(1.0, max(0.0, (near - _MELTS) / (1 - _MELTS))), photo=photo
        )

    def _print(self, row: _Print, camera: float, gone: float, t: float) -> Pose:
        here = row.comes.at(t)
        scale = 1 / max(0.05, row.spot.depth - camera)
        width = _width(self._room, row.aspect, scale) * (0.75 + 0.25 * here)
        away = _SPREAD * scale * (1 + 0.12 * (1 - here))
        drawn = width / (_LONG * min(1.0, row.aspect))
        return Pose(
            row.index,
            self.canvas[0] / 2 + row.spot.x * away,
            self.canvas[1] / 2 + row.spot.y * away + row.rises * (1 - here),
            width,
            width / row.aspect,
            swung(row.spot.lean * self.tilt, here),
            min(1.0, here * 2.2) * (1 - gone),
            Crop(),
            _ROUND * drawn,
            Shadow(4.0, 12.0, _SOFT * drawn, _DARK),
            _EDGE * drawn,
        )

    def _photo(self, near: float, photo: Pose) -> Pose:
        x, y, full = photo.under(Crop())
        width = math.exp(between(math.log(self._room.photo(self.aspect)), math.log(full), near))
        drawn = width / (_LONG_PRINT * min(1.0, self.aspect))
        return Pose(
            self.photo.index,
            between(self.canvas[0] / 2, x, near),
            between(self.canvas[1] / 2 + self._room.lower, y, near),
            width,
            width / self.aspect,
            self.tilt * (1 - near),
            1.0,
            Crop(),
            _ROUND_PRINT * drawn,
            Shadow(4.0, 14.0, _SOFT * drawn, _DARK),
            _EDGE_PRINT * drawn,
            framed=framed(1 - near),
        )


def framed(way: float) -> float:
    """How much of its white edge a picture has on the way from the full screen to a print: none
    while it could show as a line at the edge of the screen."""
    there = min(1.0, max(0.0, (way - 0.45) / 0.4))
    return there * there * (3 - 2 * there)


def _width(room: _Room, aspect: float, scale: float) -> float:
    return room.other * scale * (room.wider if aspect > 1 else 1.0)


def cloud(
    canvas: tuple[float, float],
    pictures: Sequence[ScenePicture],
    moments: GroupMoments,
    look: dict[str, float],
    photo: MainPicture,
) -> _Cloud:
    """The cloud of these pictures around `photo`, which draws back on its own beat and comes
    forward again from `alone_at`."""
    if moments.alone_at is None:
        raise ValueError("A cloud ends on its photo")
    rng = random.Random(int(look["seed"]))
    others = [n for n in range(len(pictures)) if n != photo.index]
    spots, hidden = _arranged(canvas, pictures[photo.index], [pictures[n] for n in others], rng)
    if hidden:
        raise FacesCut([others[n] for n in hidden])
    drawn_back, forward = moments.photo_at, moments.alone_at
    out = Move(drawn_back - 8 * FRAME, drawn_back + 18 * FRAME, curve(rng, 0))
    back = Move(forward, forward + _BACK, curve(rng, 0))
    moves = arrivals(rng, len(others), moments.beats, 6, (15, 25), 0.05)
    turns = list(range(len(others)))
    rng.shuffle(turns)
    prints = tuple(
        _Print(index, pictures[index].aspect, spot, moves[turns.index(n)], rng.uniform(60, 190))
        for n, (index, spot) in enumerate(zip(others, spots, strict=True))
    )
    return _Cloud(
        canvas,
        pictures[photo.index].aspect,
        look["tilt"],
        prints,
        photo,
        out,
        back,
        Move(out.start, max(move.end for move in moves)),
        moments.seconds,
    )


@dataclass(frozen=True, slots=True)
class _Sheet:
    """A print lying on the screen, seen without its lean."""

    left: float
    top: float
    width: float
    height: float
    depth: float

    def face(self, box: FaceBox) -> tuple[float, float, float, float]:
        return (
            self.left + box.x1 * self.width,
            self.top + box.y1 * self.height,
            self.left + box.x2 * self.width,
            self.top + box.y2 * self.height,
        )


def _arranged(
    canvas: tuple[float, float],
    photo: ScenePicture,
    others: Sequence[ScenePicture],
    rng: random.Random,
) -> tuple[list[_Spot], list[int]]:
    """The best of many arrangements in a ring, and which prints have a face that even that one
    hides. Hanging in front of a face costs as much as the share of it that is hidden, and so does
    the edge of the screen. A picture without a face counts with its middle, or it could end up
    behind its neighbours; that never costs another one a face."""
    faces = [main_faces(row) for row in (*others, photo)]
    parts = [boxes or [_MIDDLE] for boxes in faces]
    room = _ROOMS[frame_of(canvas)]
    size = room.photo(photo.aspect), room.photo(photo.aspect) / photo.aspect
    middle = _Sheet(
        (canvas[0] - size[0]) / 2, canvas[1] / 2 + room.lower - size[1] / 2, *size, depth=0.0
    )
    best: tuple[tuple[int, float], list[_Spot], list[int]] | None = None
    start = rng.uniform(0, 2 * math.pi)
    for _ in range(_TRIES):
        spots = _ring(room, len(others), start, rng)
        sheets = [_sheet(canvas, row, spot) for row, spot in zip(others, spots, strict=True)]
        sheets.append(middle)
        unseen = [
            [_unseen(canvas, sheet.face(face), sheet, sheets) for face in boxes]
            for sheet, boxes in zip(sheets, parts, strict=True)
        ]
        hidden = [n for n, row in enumerate(unseen[:-1]) if faces[n] and max(row) > LEAST_SEEN_CUT]
        cost = len(hidden), sum(sum(row) for row in unseen)
        if best is None or cost < best[0]:
            best = cost, spots, hidden
    assert best is not None  # noqa: S101
    return best[1], best[2]


def _ring(room: _Room, count: int, start: float, rng: random.Random) -> list[_Spot]:
    turn = start + rng.uniform(-0.25, 0.25)
    ring = [
        (math.cos(turn + 2 * math.pi * n / count), math.sin(turn + 2 * math.pi * n / count))
        for n in range(count)
    ]
    rng.shuffle(ring)
    spots = []
    for x, y in ring:
        depth = rng.uniform(1.1, 1.5)
        x = x * room.across[0] * room.across[1] * depth + rng.uniform(-70, 70)
        y = y * room.down[0] * room.down[1] * depth + rng.uniform(-70, 70)
        spots.append(_Spot(x, y, depth, own_lean(rng, rng.choice((-1, 1)))))
    return spots


def _sheet(canvas: tuple[float, float], picture: ScenePicture, spot: _Spot) -> _Sheet:
    scale = 1 / (spot.depth - _NEARER)
    width = _width(_ROOMS[frame_of(canvas)], picture.aspect, scale)
    height = width / picture.aspect
    return _Sheet(
        canvas[0] / 2 + spot.x * scale * _SPREAD - width / 2,
        canvas[1] / 2 + spot.y * scale * _SPREAD - height / 2,
        width,
        height,
        spot.depth,
    )


def _unseen(
    canvas: tuple[float, float],
    face: tuple[float, float, float, float],
    sheet: _Sheet,
    sheets: Sequence[_Sheet],
) -> float:
    """The share of a face behind another print, and the share of it off the screen."""
    x1, y1, x2, y2 = face
    area = max(1e-6, (x2 - x1) * (y2 - y1))

    def under(left: float, top: float, right: float, bottom: float) -> float:
        across, down = min(x2, right) - max(x1, left), min(y2, bottom) - max(y1, top)
        return max(0.0, across) * max(0.0, down) / area

    # The room for a neighbour's lean and shadow.
    hidden = max(
        (
            under(s.left - 12, s.top - 12, s.left + s.width + 12, s.top + s.height + 12)
            for s in sheets
            if s is not sheet and s.depth < sheet.depth
        ),
        default=0.0,
    )
    return hidden + 1 - under(10, 10, canvas[0] - 10, canvas[1] - 10)
