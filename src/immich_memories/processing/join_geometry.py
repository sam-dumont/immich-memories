"""Where a join opens on the film's frame, away from the faces of the picture under it.

A picture's faces are known on the picture. How the film frames that picture (whole beside a blur,
or cropped, and moving) isn't settled when a join is planned, so a face is taken to be anywhere
one of these ways could put it.

Places are in pixels of a frame 1080 on its short side (`join_canvas`).
"""

from __future__ import annotations

import random
from collections.abc import Sequence

import cv2
import numpy as np

from immich_memories.processing.group_leans import furthest

__all__ = [
    "CARD_WIDTH",
    "Box",
    "card_spot",
    "dive_centre",
    "leaning_card",
    "on_the_frame",
    "opening_spot",
]

# (left, top, right, bottom), as shares.
Box = tuple[float, float, float, float]

# The small picture's width as a share of the frame's.
CARD_WIDTH = 430 / 1080
# A still moves a little while it shows, and a head is larger than its face.
_MARGIN = 0.05
# An opening keeps this far from a face, when some place does, and from the edge of a picture.
_CLEAR = 150.0
_EDGE = 60.0
# Where the small picture may stand, on an upright 1080 x 1920 frame, and the room it takes there
# from its centre, its lean and its way in included.
_CARD_SPOTS = tuple(
    (x, y) for y in (1400, 480, 1470, 436, 1330, 560) for x in (350, 730, 290, 790, 430, 650)
)
_CARD_ROOM = (255.0, 412.0)
_UPRIGHT = (1080.0, 1920.0)
# How far from the middle a dive may be centred, and how close it comes to each of its two shots.
_OFF_THE_MIDDLE = (0.04, 0.1)
_DIVES = (1.9, 1.35)
# A corner of a face no larger than this may lie under it: nobody would see it.
_SLIVER = 2000.0


def on_the_frame(box: Box, picture: float, frame: float) -> Box:
    """The part of the frame this box of a picture may be on, whole or cropped. Both shapes are
    width over height."""
    wide = picture / frame
    placed = []
    for across, down in (
        (min(1.0, wide), min(1.0, 1 / wide)),
        (max(1.0, wide), max(1.0, 1 / wide)),
    ):
        left, top = (1 - across) / 2, (1 - down) / 2
        placed.append(
            (
                left + box[0] * across,
                top + box[1] * down,
                left + box[2] * across,
                top + box[3] * down,
            )
        )
    return (
        min(b[0] for b in placed) - _MARGIN,
        min(b[1] for b in placed) - _MARGIN,
        max(b[2] for b in placed) + _MARGIN,
        max(b[3] for b in placed) + _MARGIN,
    )


def opening_spot(
    faces: Sequence[Box],
    picture: float,
    frame: tuple[float, float],
    seed: int,
    side: int,
    following: float,
) -> tuple[float, float] | None:
    """Where a shape opens: away from the faces, on this side of the frame if it can, and the
    seed's choice of the places left; None on a picture that is all face. `following` is the
    shape of the picture inside it."""
    taken = _in_pixels(faces, picture, frame)
    wide, high = frame
    # WHY both pictures as if shown whole: that part of the frame is sharp however they are framed.
    across = min(wide, high * min(picture, following)) / 2 - _EDGE
    down = min(high, wide / max(picture, following)) / 2 - _EDGE
    spots = [
        (float(x), float(y))
        for x in range(200, int(wide) - 150, 80)
        for y in range(260, int(high) - 200, 80)
        if abs(x - wide / 2) <= across and abs(y - high / 2) <= down
    ] or [(wide / 2, high / 2)]
    room = {spot: min((_apart(spot, face) for face in taken), default=999.0) for spot in spots}
    furthest = max(room.values())
    if furthest <= 0:
        return None
    enough = min(_CLEAR, 0.8 * furthest)
    clear = [spot for spot in spots if room[spot] >= enough]
    beside = [spot for spot in clear if (spot[0] - wide / 2) * side > 0.12 * wide]
    return random.Random(seed + 1).choice(beside or clear)


def card_spot(
    faces: Sequence[Box], picture: float, frame: tuple[float, float], seed: int, _side: int = 1
) -> tuple[float, float] | None:
    """The centre of a small picture that covers no face, the seed's choice; None without one."""
    taken = _in_pixels(faces, picture, frame)
    by = frame[0] / _UPRIGHT[0], frame[1] / _UPRIGHT[1]

    def covered(spot: tuple[float, float]) -> float:
        reach = _CARD_ROOM
        card = (spot[0] - reach[0], spot[1] - reach[1], spot[0] + reach[0], spot[1] + reach[1])
        return sum(
            _shared(card, (f[0] / by[0], f[1] / by[1], f[2] / by[0], f[3] / by[1])) for f in taken
        )

    least = min(map(covered, _CARD_SPOTS))
    if least > _SLIVER:
        return None
    rng = random.Random(seed + 1)
    x, y = rng.choice([spot for spot in _CARD_SPOTS if covered(spot) <= least + _SLIVER])
    return (x + rng.uniform(-14, 14)) * by[0], (y + rng.uniform(-22, 22)) * by[1]


def leaning_card(
    faces: Sequence[Box],
    picture: float,
    frame: tuple[float, float],
    at: tuple[float, float],
    lean: float,
) -> tuple[float, tuple[float, float]]:
    """The degrees the small picture leans for this share (-1 to 1) of what it may, and its centre:
    this one, or as near to it as all of it stays on the frame. It covers no more of a face than
    when it stands straight."""
    size = CARD_WIDTH * frame[0], CARD_WIDTH * frame[1]
    taken = [
        np.array([(b[0], b[1]), (b[2], b[1]), (b[2], b[3]), (b[0], b[3])], np.float32)
        for b in _in_pixels(faces, picture, frame)
    ]

    def centre(tilt: float) -> tuple[float, float]:
        reach = cv2.boxPoints(((0.0, 0.0), size, tilt)).max(axis=0)
        x, y = (
            min(max(place, float(half)), side - float(half))
            for place, half, side in zip(at, reach, frame, strict=True)
        )
        return x, y

    def covered(tilt: float) -> float:
        card = cv2.boxPoints((centre(tilt), size, tilt))
        return sum(cv2.intersectConvexConvex(card, face)[0] for face in taken)

    most = max(_SLIVER, covered(0.0))
    tilt = furthest(lean, lambda one: covered(one) <= most)
    return tilt, centre(tilt)


def dive_centre(
    rng: random.Random, shots: Sequence[tuple[Sequence[Box] | None, float]], frame: float
) -> tuple[float, float]:
    """Where a dive from the first of two shots into the second is centred: beside the middle, but
    never where it would push more of a face off the screen than from the middle itself.

    Each shot is its faces and its shape; with faces nobody knows, the middle it stays."""
    middle = (0.5, 0.5)
    if any(faces is None for faces, _ in shots):
        return middle
    faces = [
        (on_the_frame(face, picture, frame), zoom)
        for (known, picture), zoom in zip(shots, _DIVES, strict=True)
        for face in known or ()
    ]
    for _ in range(12):
        x, y = (0.5 + rng.choice((-1, 1)) * rng.uniform(*_OFF_THE_MIDDLE) for _ in "xy")
        if all(_kept(face, (x, y), zoom) >= _kept(face, middle, zoom) for face, zoom in faces):
            return round(x, 3), round(y, 3)
    return middle


def _kept(face: Box, centre: tuple[float, float], zoom: float) -> float:
    """The area of a face still on the screen when a zoom on this centre is at its closest."""
    left, top = (at - at / zoom for at in centre)
    return _shared(face, (left, top, left + 1 / zoom, top + 1 / zoom))


def _in_pixels(faces: Sequence[Box], picture: float, frame: tuple[float, float]) -> list[Box]:
    wide, high = frame
    placed = [on_the_frame(face, picture, wide / high) for face in faces]
    return [(b[0] * wide, b[1] * high, b[2] * wide, b[3] * high) for b in placed]


def _apart(spot: tuple[float, float], face: Box) -> float:
    left, top, right, bottom = face
    return max(
        abs(spot[0] - (left + right) / 2) - (right - left) / 2,
        abs(spot[1] - (top + bottom) / 2) - (bottom - top) / 2,
    )


def _shared(a: Box, b: Box) -> float:
    """The area two boxes share."""
    across = min(a[2], b[2]) - max(a[0], b[0])
    down = min(a[3], b[3]) - max(a[1], b[1])
    return max(0.0, across) * max(0.0, down)
