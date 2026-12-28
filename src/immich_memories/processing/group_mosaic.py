"""The mosaic: leaning columns of pictures glide in, stand still, and one comes forward.

The pictures are all of one size: upright in the three columns of an upright film. On a wide or
square one there are more columns, and the pictures get the size and shape that cover the whole
screen however the mosaic leans. The columns come in on the beats, from above or below, and each
starts a little higher or lower than its neighbours. At the end the group's photo grows from
its place until it fills the screen, on a beat.
"""

from __future__ import annotations

import math
import random
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from itertools import combinations

from immich_memories.processing.group_curves import FRAME, Move, between, curve
from immich_memories.processing.group_grids import MOSAIC, UPRIGHT, Grid, frame_of, whole_grid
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
    crop_to,
    main_faces,
    turned,
)

__all__ = ["mosaic"]

# Width over height of every picture of an upright film.
_SHAPE = 3 / 4
# Pixels of a screen 1080 wide: a picture's width, and the space between two.
_WIDTH, _GAP = 372.0, 26.0
# With four rows the pictures get smaller, down to where the rows are this much of the height.
_FULL_WIDTH, _TALL = 352.0, 1.02
# A column starts higher or lower by up to this share of a picture, the middle one by less.
_UNEVEN, _UNEVEN_MIDDLE = 0.13, 0.4
# On a wide or square film it does by up to this share, and the mosaic goes this many pixels past
# every edge of the screen, for its round corners.
_UNEVEN_WIDE, _PAST_EDGE = 0.08, 12.0
# With only two rows every picture touches an edge of the screen: less of each is off it like this.
_UNEVEN_TWO_ROWS = 0.03
# How round the corners are and how soft the shadow, in shares of the picture's width.
_ROUND_MAIN, _ROUND = 80 / 1080, 40 / 600
_SOFT = 14 / 300
# How far inside the screen a face stays.
_FACE_MARGIN = 14.0
_TRIES = 3000
# The photo takes this long to come forward, and melts into itself full screen at the end of it.
_FORWARD = 20 * FRAME
_MELTS = 0.94


@dataclass(frozen=True, slots=True)
class _Glides:
    """How a picture comes in: along its column from this far, with a turn of its own."""

    move: Move
    off: float
    turn: float


@dataclass(frozen=True, slots=True)
class _Mosaic:
    canvas: tuple[int, int]
    tilt: float
    # Each place's middle, from the middle of the screen, before the whole leans.
    spots: tuple[tuple[float, float], ...]
    size: tuple[float, float]
    # Which picture each place has, row by row, and the part of it that shows.
    order: tuple[int, ...]
    crops: tuple[Crop, ...]
    glides: tuple[_Glides, ...]
    main: int
    photo: MainPicture
    forward: Move
    seconds: float

    @property
    def grounds(self) -> tuple[Ground, ...]:
        return (Ground(),)

    @property
    def places(self) -> tuple[Place, ...]:
        poses = {pose.index: pose for pose in self.at(self.stands[0]).poses}
        rows = [poses[index] for index in sorted(poses)]
        return tuple(Place(row.x, row.y, row.width, row.height, row.crop) for row in rows)

    @property
    def stands(self) -> tuple[float, float]:
        return max(row.move.end for row in self.glides), self.forward.start

    @property
    def alone(self) -> tuple[float, float]:
        return self.forward.end, math.inf

    def at(self, t: float) -> Moment:
        # Its slow move is under way as it comes forward, and just goes on where it lands.
        since = self.forward.start
        photo = self.photo.alone(t - since, self.seconds - since)
        if t >= self.forward.end:
            return Moment((), alone=1.0, photo=photo)
        near = min(1.0, self.forward.at(t))
        poses = [self._pose(place, t) for place in range(len(self.spots)) if place != self.main]
        shown = [pose for pose in poses if self._shows(pose)]
        shown.append(self._coming_forward(self._pose(self.main, t), near, photo))
        return Moment(
            tuple(shown),
            veil=0.0 if self.photo.fills else min(1.0, max(0.0, (near - 0.45) / 0.49)),
            alone=max(0.0, (near - _MELTS) / (1 - _MELTS)),
            photo=photo,
        )

    def _shows(self, pose: Pose) -> bool:
        return -pose.height < pose.y < self.canvas[1] + pose.height

    def _pose(self, place: int, t: float) -> Pose:
        glides, (x, y), (width, height) = self.glides[place], self.spots[place], self.size
        left = 1 - glides.move.at(t)
        dx, dy = turned(x, y + glides.off * left, self.tilt)
        unit = min(self.canvas) / 1080
        return Pose(
            self.order[place],
            self.canvas[0] / 2 + dx,
            self.canvas[1] / 2 + dy,
            width,
            height,
            self.tilt + glides.turn * left,
            1.0,
            self.crops[place],
            width * (_ROUND_MAIN if place == self.main else _ROUND),
            Shadow(4 * unit, 10 * unit, width * _SOFT),
        )

    def _coming_forward(self, pose: Pose, near: float, photo: Pose) -> Pose:
        """On the way to where the picture lies exactly over itself full screen."""
        if near <= 0 or pose.shadow is None:
            return pose
        whole, tile = photo.crop, pose.crop
        full_width = photo.width / whole.width
        full_height = photo.height / whole.height
        x = self.canvas[0] / 2 + (tile.x - whole.x) * full_width
        y = self.canvas[1] / 2 + (tile.y - whole.y) * full_height
        width, shape = (
            between(pose.width, tile.width * full_width, near),
            self.size[0] / self.size[1],
        )
        return replace(
            pose,
            x=between(pose.x, x, near),
            y=between(pose.y, y, near),
            width=width,
            height=width / shape,
            angle=pose.angle * (1 - near),
            radius=width * _ROUND_MAIN,
            shadow=replace(
                pose.shadow, blur=width * _SOFT, dark=pose.shadow.dark * max(0.0, 1 - near)
            ),
        )


def mosaic(
    canvas: tuple[int, int],
    pictures: Sequence[ScenePicture],
    moments: GroupMoments,
    look: dict[str, float],
    photo: MainPicture,
    cells: str = UPRIGHT,
) -> _Mosaic:
    """The mosaic of these pictures with `photo` near its middle. Its columns share the beats.
    Raises `FacesCut` for pictures whose faces would be cut wherever they stand."""
    frame = frame_of(canvas)
    grid = whole_grid(MOSAIC, len(pictures), frame, cells)
    if grid is None or grid.pictures != len(pictures):
        raise ValueError("A mosaic has no empty place and no picture too many")
    if moments.alone_at is None:
        raise ValueError("A mosaic ends on its photo")
    rng = random.Random(int(look["seed"]))
    tilt, columns, rows, count = look["tilt"], grid.columns, grid.rows, len(pictures)
    upright = frame == UPRIGHT
    width, height, gap = _sizes(canvas, rows) if upright else _covering(canvas, grid, tilt)
    shape = _SHAPE if upright else width / height
    # An even number of rows has two in the middle.
    middle_row = rows // 2 if rows % 2 else rows // 2 - (rng.random() < 0.5)
    main = columns * middle_row + 1
    spots = _leaning_spots(grid, (width, height, gap), rng, _UNEVEN if upright else _uneven(grid))
    found = [crop_to(picture, shape) for picture in pictures]
    crops = [crop for crop in found if crop is not None]
    if len(crops) < count:
        raise FacesCut([index for index, crop in enumerate(found) if crop is None])
    corners = [_corner(canvas, spot, tilt, (width, height)) for spot in spots]

    def lost(index: int, place: int) -> float:
        return _lost(pictures[index], crops[index], corners[place], (width, height), canvas)

    if not upright:
        # Every place may be at an edge of the screen: it gets the one that shows its faces best.
        middles = _middles(grid)
        rng.shuffle(middles)
        main = min(middles, key=lambda place: lost(photo.index, place))
        if lost(photo.index, main) > LEAST_SEEN_CUT:
            raise FacesCut([photo.index])
    order = _in_places(lost, count, main, photo.index, rng)
    return _Mosaic(
        canvas,
        tilt,
        spots,
        (width, height),
        order,
        tuple(crops[index] for index in order),
        _columns_glide(moments.beats, grid, height, look["way"], canvas, rng),
        main,
        photo.from_whole,
        Move(moments.alone_at - _FORWARD, moments.alone_at, curve(rng, 0)),
        moments.seconds,
    )


def _leaning_spots(
    grid: Grid, size: tuple[float, float, float], rng: random.Random, uneven_by: float
) -> tuple[tuple[float, float], ...]:
    """The middle of each place around the middle of the screen, before the whole leans."""
    width, height, gap = size
    columns = grid.columns
    uneven = [rng.uniform(-uneven_by, uneven_by) * height for _ in range(columns)]
    if columns == 3:
        uneven[1] *= _UNEVEN_MIDDLE
    middle, across = (grid.rows - 1) / 2, (columns - 1) / 2
    return tuple(
        (
            (place % columns - across) * (width + gap),
            (place // columns - middle) * (height + gap) + uneven[place % columns],
        )
        for place in range(grid.pictures)
    )


def _in_places(
    lost: Callable[[int, int], float], count: int, main: int, photo: int, rng: random.Random
) -> tuple[int, ...]:
    """Which picture each place gets: the photo its own, the others where their faces show."""
    others = [index for index in range(count) if index != photo]
    free = [place for place in range(count) if place != main]
    costs = [[lost(index, place) for place in free] for index in others]
    goes = _matched(costs, rng)
    if cut := [others[n] for n, at in enumerate(goes) if costs[n][at] > LEAST_SEEN_CUT]:
        raise FacesCut(cut)
    shown = {main: photo} | {free[at]: others[n] for n, at in enumerate(goes)}
    return tuple(shown[place] for place in range(count))


def _sizes(canvas: tuple[int, int], rows: int) -> tuple[float, float, float]:
    """A picture's width and height, and the space between two."""
    unit = min(canvas) / 1080
    width = _WIDTH
    if rows > 3:
        width = min(_FULL_WIDTH, (canvas[1] / unit * _TALL / rows - _GAP) * _SHAPE)
    return width * unit, width * unit / _SHAPE, _GAP * unit


def _middles(grid: Grid) -> list[int]:
    """The places nearest to the middle: one, or two or four where a side has an even number."""
    return [
        row * grid.columns + column
        for row in sorted({(grid.rows - 1) // 2, grid.rows // 2})
        for column in sorted({(grid.columns - 1) // 2, grid.columns // 2})
    ]


def _uneven(grid: Grid) -> float:
    return _UNEVEN_TWO_ROWS if grid.rows == 2 else _UNEVEN_WIDE


def _covering(canvas: tuple[int, int], grid: Grid, tilt: float) -> tuple[float, float, float]:
    """A picture's width and height, and the space between two, for which the mosaic covers every
    corner of the screen at this lean, however high or low its columns start."""
    unit = min(canvas) / 1080
    gap, past = _GAP * unit, 2 * _PAST_EDGE * unit
    cos, sin = math.cos(math.radians(tilt)), abs(math.sin(math.radians(tilt)))
    across = canvas[0] * cos + canvas[1] * sin + past
    down = canvas[0] * sin + canvas[1] * cos + past
    width = (across - (grid.columns - 1) * gap) / grid.columns
    height = (down - (grid.rows - 1) * gap) / (grid.rows - 2 * _uneven(grid))
    return width, height, gap


def _columns_glide(
    beats: Sequence[float],
    grid: Grid,
    height: float,
    way: float,
    canvas: tuple[int, int],
    rng: random.Random,
) -> tuple[_Glides, ...]:
    """The columns share the beats, in an order of the seed's, neighbours from opposite sides; the
    picture in the middle of a column lands on the beat, the others a few frames around it."""
    unit, columns, rows, count = min(canvas) / 1080, grid.columns, grid.rows, grid.pictures
    order = list(range(columns))
    rng.shuffle(order)
    glides: dict[int, _Glides] = {}
    # How far apart the columns start and how long they glide follows their beat.
    of_beat = [n * min(len(beats), columns) // columns for n in range(columns)]
    for turn, column in zip(of_beat, order, strict=True):
        beat = beats[turn]
        side = way if column % 2 else -way
        for place in range(column, count, columns):
            lands = beat + (0 if place // columns == rows // 2 else rng.uniform(-3, 11)) * FRAME
            glides[place] = _Glides(
                Move(
                    (rng.uniform(-9, -3) + 4 * turn) * FRAME, lands + 4 * FRAME, curve(rng, 0.035)
                ),
                side * (height * (0.9 + 0.45 * turn) + rng.uniform(0, 90) * unit),
                rng.uniform(-3.5, 3.5),
            )
    return tuple(glides[place] for place in range(count))


def _corner(
    canvas: tuple[int, int], spot: tuple[float, float], tilt: float, size: tuple[float, float]
) -> tuple[float, float]:
    x, y = turned(*spot, tilt)
    return canvas[0] / 2 + x - size[0] / 2, canvas[1] / 2 + y - size[1] / 2


def _lost(
    picture: ScenePicture,
    crop: Crop,
    corner: tuple[float, float],
    size: tuple[float, float],
    canvas: tuple[int, int],
) -> float:
    """How much of the picture's faces is outside the screen in this place, summed."""
    margin = _FACE_MARGIN * min(canvas) / 1080
    lost = 0.0
    left, top = crop.x - crop.width / 2, crop.y - crop.height / 2
    for face in main_faces(picture):
        x1, x2 = (corner[0] + (x - left) / crop.width * size[0] for x in (face.x1, face.x2))
        y1, y2 = (corner[1] + (y - top) / crop.height * size[1] for y in (face.y1, face.y2))
        across = max(0.0, min(x2, canvas[0] - margin) - max(x1, margin))
        down = max(0.0, min(y2, canvas[1] - margin) - max(y1, margin))
        lost += 1 - across * down / max(1.0, (x2 - x1) * (y2 - y1))
    return lost


def _matched(lost: Sequence[Sequence[float]], rng: random.Random) -> list[int]:
    """Which place each picture gets: many orders are tried, and the one that hides the least of
    the faces is kept."""
    order = list(range(len(lost)))
    best, least = order.copy(), math.inf
    for _ in range(_TRIES):
        rng.shuffle(order)
        cost = sum(row[at] for row, at in zip(lost, order, strict=True))
        if cost < least - 1e-9:
            best, least = order.copy(), cost
        if least < 1e-6:
            return best
    # Two pictures change places as long as that shows more of a face.
    better = True
    while better:
        better = False
        for a, b in combinations(range(len(best)), 2):
            now = lost[a][best[a]] + lost[b][best[b]]
            if lost[a][best[b]] + lost[b][best[a]] < now - 1e-9:
                best[a], best[b] = best[b], best[a]
                better = True
    return best
