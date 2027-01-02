"""The inset run: the photo keeps the screen, and the others show one by one in its free part.

Each stays three beats in the space over or under the faces, and slides away for the next. The
photo goes on with its own slow move behind them, a little darker while they are there. On a wide
film the free part is at a side of the faces, and they slide up and down.
"""

from __future__ import annotations

import math
import random
from collections.abc import Sequence
from dataclasses import dataclass, replace
from itertools import pairwise

from immich_memories.analysis.facts.subject_framing import FaceBox
from immich_memories.processing.group_curves import FRAME, Move, calm
from immich_memories.processing.group_grids import WIDE, frame_of
from immich_memories.processing.group_leans import own_lean, swung
from immich_memories.processing.group_scene import (
    Crop,
    Ground,
    GroupMoments,
    MainPicture,
    Moment,
    NoPlace,
    Place,
    Pose,
    ScenePicture,
    Shadow,
    crops_to,
    placed,
)

__all__ = ["inset_run"]

# Pixels of a screen 1080 wide: an upright print and a wide one, as large as there is room for.
_UPRIGHT, _WIDE = (640.0, 800.0), (900.0, 675.0)
# The most room there is for them across on a wide film.
_MOST_ACROSS = 900.0
_EDGE, _ROUND = 11.0, 40.0
_SOFT, _DARK = 24 / 360, 0.5
_MOST_ROOM = 815.0
# Room kept from the faces and the edge of the screen.
_FROM_FACES, _FROM_EDGE = 20.0, 40.0
# With less room than this a picture is too small to be worth it.
_LEAST_ROOM = 420.0
_DARKER = 0.14


class _Crowded(NoPlace):
    why = "leaves no room for other pictures"


@dataclass(frozen=True, slots=True)
class _Window:
    index: int
    crop: Crop
    size: tuple[float, float]
    drawn: float
    x: float
    y: float
    angle: float
    # How far it slides on its way in: to the side, and down.
    slides: tuple[float, float]
    comes: Move
    goes: Move


@dataclass(frozen=True, slots=True)
class _InsetRun:
    canvas: tuple[float, float]
    windows: tuple[_Window, ...]
    photo: MainPicture
    darkens: Move
    lightens: Move
    seconds: float

    @property
    def grounds(self) -> tuple[Ground, ...]:
        return (Ground(self.photo.index, shown=True),)

    @property
    def places(self) -> tuple[Place, ...]:
        shown = [self._window(row, row.comes.end) for row in self.windows]
        return placed([self.photo.whole, *shown])

    @property
    def stands(self) -> tuple[float, float]:
        """While the last one is there: the photo itself never quite stands."""
        return self.windows[-1].comes.end, self.windows[-1].goes.start

    @property
    def alone(self) -> tuple[float, float]:
        return 0.0, self.windows[0].comes.start

    def at(self, t: float) -> Moment:
        light = 1 - _DARKER * self.darkens.at(t) * (1 - self.lightens.at(t))
        behind = self.photo.alone(t, self.seconds)
        shown = [
            self._window(row, t)
            for row in self.windows
            if t > row.comes.start and row.goes.at(t) < 1
        ]
        return Moment((replace(behind, light=light), *shown), light=light)

    def _window(self, row: _Window, t: float) -> Pose:
        here, gone = row.comes.at(t), row.goes.at(t)
        size = (0.7 + 0.3 * here) * (1 - 0.18 * gone)
        width, height = row.size[0] * size, row.size[1] * size
        return Pose(
            row.index,
            row.x + row.slides[0] * (1 - here) - row.slides[0] * 0.7 * gone,
            row.y + row.slides[1] * (1 - here) - row.slides[1] * 0.7 * gone,
            width,
            height,
            swung(row.angle, here),
            min(1.0, here * 2) * (1 - gone),
            row.crop,
            _ROUND * row.drawn * size,
            Shadow(0.0, 16.0, width * _SOFT, _DARK),
            _EDGE * row.drawn * size,
        )


def _faces(picture: ScenePicture, photo: MainPicture, lasts: float) -> list[FaceBox]:
    # The window stays put while the photo moves. Each face edge travels between
    # its positions at the ends of the move, so keep both clear.
    return [
        pose.crop.within(face)
        for pose in (photo.alone(0, lasts), photo.alone(lasts, lasts))
        for face in picture.faces
    ]


def _free_part(
    canvas: tuple[float, float], picture: ScenePicture, photo: MainPicture, lasts: float
) -> tuple[float, float]:
    """The middle of the largest free part, under or over the faces, and how high it is."""
    top = photo.whole.y - photo.height / 2
    rows = [
        (top + face.y1 * photo.height, top + face.y2 * photo.height)
        for face in _faces(picture, photo, lasts)
        if face.area > 0
    ] or [(0.0, canvas[1] / 2)]
    lowest = max(y2 + 0.12 * (y2 - y1) for y1, y2 in rows)
    highest = min(y1 - 0.25 * (y2 - y1) for y1, y2 in rows)
    if canvas[1] - lowest >= highest:
        room = min(_MOST_ROOM, canvas[1] - lowest - _FROM_EDGE - _FROM_FACES)
        return lowest + _FROM_FACES + room / 2, room
    room = min(_MOST_ROOM, highest - _FROM_EDGE - _FROM_FACES)
    return _FROM_EDGE + room / 2, room


def _free_side(
    canvas: tuple[float, float],
    picture: ScenePicture,
    photo: MainPicture,
    lasts: float,
    rng: random.Random,
) -> tuple[float, float]:
    """The same on a wide film: the middle of the larger free side, and how wide it is. Without a
    face the seed says which."""
    left = photo.whole.x - photo.width / 2
    sides = [
        (left + face.x1 * photo.width, left + face.x2 * photo.width)
        for face in _faces(picture, photo, lasts)
        if face.area > 0
    ] or [rng.choice([(0.0, canvas[0] / 2), (canvas[0] / 2, canvas[0])])]
    first = min(x1 - 0.2 * (x2 - x1) for x1, x2 in sides)
    last = max(x2 + 0.2 * (x2 - x1) for x1, x2 in sides)
    if canvas[0] - last >= first:
        room = min(_MOST_ACROSS, canvas[0] - last - _FROM_EDGE - _FROM_FACES)
        return last + _FROM_FACES + room / 2, room
    room = min(_MOST_ACROSS, first - _FROM_EDGE - _FROM_FACES)
    # Next to the faces and not at the far edge, as on the other side.
    return first - _FROM_FACES - room / 2, room


def inset_run(
    canvas: tuple[float, float],
    pictures: Sequence[ScenePicture],
    moments: GroupMoments,
    look: dict[str, float],
    photo: MainPicture,
) -> _InsetRun:
    """The others over `photo`, one from each beat to the next; the last goes on `alone_at`."""
    others = [n for n in range(len(pictures)) if n != photo.index]
    if moments.alone_at is None or not others or len(moments.beats) != len(others):
        raise ValueError("An inset run needs a beat for each picture, and one for the last to go")
    rng = random.Random(int(look["seed"]))
    wide = frame_of(canvas) == WIDE
    if wide:
        middle, room = _free_side(canvas, pictures[photo.index], photo, moments.seconds, rng)
    else:
        middle, room = _free_part(canvas, pictures[photo.index], photo, moments.seconds)
    if room < _LEAST_ROOM:
        raise _Crowded([photo.index])
    sizes = [_WIDE if row.aspect > 1 else _UPRIGHT for row in pictures]
    shapes = [width / height for width, height in sizes]
    shapes[photo.index] = pictures[photo.index].aspect
    crops = crops_to(pictures, shapes)
    ends = min(moments.alone_at, moments.seconds - 14 * FRAME)
    windows = []
    for number, (beat, until) in enumerate(pairwise([*moments.beats, ends])):
        index = others[number]
        comes = Move(beat - 8 * FRAME, beat + rng.uniform(7, 13) * FRAME, calm(rng))
        goes = Move(
            until - rng.uniform(9, 12) * FRAME, until + rng.uniform(2, 5) * FRAME, calm(rng)
        )
        width, height = sizes[index]
        angle = own_lean(rng, look["tilt"]) * (1 if number % 2 == 0 else -1)
        # The room it takes with its lean, across and down.
        lean = math.radians(abs(angle))
        across = width * math.cos(lean) + height * math.sin(lean)
        down = height * math.cos(lean) + width * math.sin(lean)
        drawn = min(1.0, room / (across if wide else down))
        half = canvas[1] / 2 if wide else canvas[0] / 2
        aside = max(0.0, half - (down if wide else across) * drawn / 2 - _FROM_EDGE)
        spot = half + rng.uniform(-0.7, 0.7) * aside
        slides = rng.choice((-1, 1)) * rng.uniform(50, 140)
        size = (width * drawn, height * drawn)
        x, y = (middle, spot) if wide else (spot, middle)
        way = (0.0, slides) if wide else (slides, 0.0)
        windows.append(_Window(index, crops[index], size, drawn, x, y, angle, way, comes, goes))
    first = moments.beats[0]
    return _InsetRun(
        canvas,
        tuple(windows),
        photo,
        Move(first - 8 * FRAME, first + 10 * FRAME),
        Move(ends - 10 * FRAME, ends + 6 * FRAME),
        moments.seconds,
    )
