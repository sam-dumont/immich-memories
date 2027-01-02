"""The tilted view of a route map as kernels: `sight.meets`, `Tilted` and `clear_of_hills` on the GPU.

The same steps, the same reads and the same sums as there, so both draw the same map. A map's
heights and all its copies of the ground go up once; each frame is marched, coloured and laid onto
the screen on the device and comes back once.

Only imported once `gpu_view` has seen the kernel library run on a GPU.

Places are counted in the map's cells and stay below some thousands: single precision, all that
Metal has, is then finer than a hundredth of the finest cell.

Note: this module does NOT use 'from __future__ import annotations' because kernel signatures need
actual type objects, not string annotations.
"""

import math
from collections.abc import Sequence

import numpy as np

from immich_memories.route_map.close_up import BLOCK, CloseUp
from immich_memories.route_map.gpu_view import Scene
from immich_memories.route_map.ink import HARDLY, Layer, Pixels, Stroke
from immich_memories.route_map.plane import Floats32
from immich_memories.route_map.sight import ACROSS, EARTH_BENDS, NO_EDGE, NOWHERE, Sight
from immich_memories.route_map.terrain import Terrain
from immich_memories.route_map.view import CALMER, ENDS, SKY_AT, THICKENS
from immich_memories.titles.gpu_kernel_backend import ti
from immich_memories.tracks.line import Floats

_Reals = ti.types.ndarray(dtype=ti.f32, ndim=1)
_Plane = ti.types.ndarray(dtype=ti.f32, ndim=2)
_Whole = ti.types.ndarray(dtype=ti.i32, ndim=2)
_Colours = ti.types.ndarray(dtype=ti.u32, ndim=1)
_vec2 = ti.types.vector(2, ti.f32)
_vec3 = ti.types.vector(3, ti.f32)
_vec4 = ti.types.vector(4, ti.f32)


@ti.func
def _height(heights: ti.template(), across: ti.f32, down: ti.f32) -> ti.f32:
    """Between the cells; past the edge, as at the edge."""
    left, top = ti.floor(across), ti.floor(down)
    right, low = across - left, down - top
    rows, columns = heights.shape[0], heights.shape[1]
    x0 = ti.math.clamp(ti.cast(left, ti.i32), 0, columns - 1)
    x1 = ti.math.clamp(ti.cast(left, ti.i32) + 1, 0, columns - 1)
    y0 = ti.math.clamp(ti.cast(top, ti.i32), 0, rows - 1)
    y1 = ti.math.clamp(ti.cast(top, ti.i32) + 1, 0, rows - 1)
    above = heights[y0, x0] * (1 - right) + heights[y0, x1] * right
    below = heights[y1, x0] * (1 - right) + heights[y1, x1] * right
    return above * (1 - low) + below * low


@ti.func
def _row(
    heights: ti.template(), eye: _vec3, away: ti.f32, aside: ti.f32, ahead: ti.f32, start: ti.f32,
    a_row: ti.f32,
) -> ti.f32:  # fmt: skip
    """The row on which the ground stands that is so far away. The eye is in cells, but its height."""
    high = _height(heights, eye[0] + away * aside, eye[1] - away * ahead)
    slope = (high - eye[2]) / away - away / EARTH_BENDS
    return (ti.atan2(slope, 1.0) - start) * a_row - 0.5


@ti.func
def _crest(before: ti.f32, at: ti.f32, after: ti.f32) -> ti.f32:
    """How high the ground gets around a step: between two of them a crest is a little higher."""
    top = at
    if before > NOWHERE and after > NOWHERE and at > before and at >= after:
        rises, bends = after - before, 2 * at - before - after
        top += rises * rises / (8 * ti.max(bends, 1e-6))
    return top


@ti.func
def _reach(
    away: ti.template(), column: ti.i32, filled: ti.i32, until: ti.i32, before: ti.f32, at: ti.f32,
    near: ti.f32, far: ti.f32,
) -> ti.i32:  # fmt: skip
    """The distance of each row from `filled` that the ground reaches between two steps; the first
    row it doesn't reach."""
    row = filled
    while row <= until:
        share = ti.math.clamp((row - before) / ti.max(at - before, 1e-6), 0.0, 1.0)
        away[row, column] = near * (1 - share) + far * share
        row += 1
    return row


@ti.func
def _ends(
    edge: ti.template(), column: ti.i32, rows: ti.i32, highest: ti.f32, hides: ti.f32, last: _vec2
) -> _vec2:
    """A hill ends on the row `highest`. Of several in one cell the one that hides the most is
    kept: `last` is the cell written before this and how much that one hides."""
    cell, now = ti.floor(highest + 0.5), last
    if cell >= 0 and cell < rows and (cell != last[0] or hides >= last[1]):
        edge[ti.cast(cell, ti.i32), column] = highest - cell + 0.5
        now = _vec2(cell, hides)
    return now


@ti.kernel
def _march(
    heights: _Plane, steps: _Reals, aside: _Reals, ahead: _Reals, away: _Plane, edge: _Plane,
    eye: _vec3, start: ti.f32, a_row: ti.f32, rows: ti.i32,
):  # fmt: skip
    """`sight.meets`: every column outwards, step by step."""
    count = steps.shape[0]
    for row, column in ti.ndrange(rows, aside.shape[0]):
        edge[row, column] = NO_EDGE
    for column in range(aside.shape[0]):
        sin, cos = aside[column], ahead[column]
        before, highest, hill, filled = NOWHERE, NOWHERE, 0, 0
        last = _vec2(-1.0, 0.0)
        at = _row(heights, eye, steps[0], sin, cos, start, a_row)
        for step in range(count):
            after = NOWHERE
            if step + 1 < count:
                after = _row(heights, eye, steps[step + 1], sin, cos, start, a_row)
            top = _crest(before, at, after)
            if top > highest:
                # What comes up behind a hill shows where that ends.
                if before < highest:
                    hides = steps[step] / steps[hill]
                    last = _ends(edge, column, rows, highest, hides, last)
                until = ti.min(ti.cast(ti.floor(top), ti.i32), rows - 1)
                near = steps[ti.max(step - 1, 0)]
                filled = _reach(away, column, filled, until, before, at, near, steps[step])
                highest, hill = top, step
            before, at = at, after
        # The last one stands against the sky, which hides nothing behind it.
        _ends(edge, column, rows, highest, 1e9, last)
        furthest = steps[count - 1]
        _reach(away, column, filled, rows - 1, before, at, furthest, furthest)


@ti.func
def _rgb(packed: ti.u32) -> _vec3:
    return _vec3(
        ti.cast(packed & 255, ti.f32),
        ti.cast((packed >> 8) & 255, ti.f32),
        ti.cast((packed >> 16) & 255, ti.f32),
    )


@ti.func
def _read(
    colours: ti.template(), first: ti.i32, rows: ti.i32, columns: ti.i32, across: ti.f32,
    down: ti.f32,
) -> _vec3:  # fmt: skip
    """A colour between the pixels of the picture that begins at `first`."""
    left, top = ti.floor(across), ti.floor(down)
    right, low = across - left, down - top
    x0 = ti.math.clamp(ti.cast(left, ti.i32), 0, columns - 1)
    x1 = ti.math.clamp(ti.cast(left, ti.i32) + 1, 0, columns - 1)
    y0 = first + columns * ti.math.clamp(ti.cast(top, ti.i32), 0, rows - 1)
    y1 = first + columns * ti.math.clamp(ti.cast(top, ti.i32) + 1, 0, rows - 1)
    above = _rgb(colours[y0 + x0]) * (1 - right) + _rgb(colours[y0 + x1]) * right
    below = _rgb(colours[y1 + x0]) * (1 - right) + _rgb(colours[y1 + x1]) * right
    return above * (1 - low) + below * low


@ti.func
def _copy(
    ground: ti.template(), copies: ti.template(), close: ti.template(), sheets: ti.template(),
    places: ti.template(), number: ti.i32, across: ti.f32, down: ti.f32, row: ti.i32,
    column: ti.i32,
) -> _vec3:  # fmt: skip
    """The ground at a place, in cells of the map, from one of its copies: 0 is the map itself,
    each after it is half as fine, each before it twice as fine and only there close by."""
    colour = _vec3(0.0)
    if number >= 0:
        size = ti.pow(2.0, ti.cast(number, ti.f32))
        colour = _read(
            ground, copies[number, 0], copies[number, 1], copies[number, 2],
            across / size - 0.5, down / size - 0.5,
        )  # fmt: skip
    else:
        sheet = -number - 1
        many = ti.pow(2.0, ti.cast(-number, ti.f32))
        place = ti.max(places[sheet * sheets[0, 5] + row, column], 0)
        side, wide = sheets[sheet, 3], sheets[sheet, 4]
        colour = _read(
            close, sheets[sheet, 0], sheets[sheet, 1], sheets[sheet, 2],
            (across - column * BLOCK) * many + (place % wide) * side + 0.5,
            (down - row * BLOCK) * many + (place // wide) * side + 0.5,
        )  # fmt: skip
    return colour


@ti.kernel
def _colour(
    away: _Plane, shown: ti.types.ndarray(dtype=ti.u32, ndim=2), aside: _Reals, ahead: _Reals,
    ground: _Colours, copies: _Whole, close: _Colours, sheets: _Whole, places: _Whole,
    halved: _Whole, eye: _vec3, furthest: ti.f32, cell: ti.f32, focal: ti.f32, air: _vec3,
    haze: _vec3, sky: _vec3, start: ti.f32, a_row: ti.f32, rows: ti.i32,
):  # fmt: skip
    """What each direction and angle shows, under its air."""
    for row, column in ti.ndrange(rows, aside.shape[0]):
        there = away[row, column]
        above = ti.abs(away[ti.min(row + 1, rows - 1), column] - there)
        below = ti.abs(there - away[ti.max(row - 1, 0), column])
        deep = ti.min(above, below)
        part = (ti.cast(column % ACROSS, ti.f32) + 0.5) / ACROSS - 0.5
        x, y = eye[0] + there * aside[column], eye[1] - there * ahead[column]
        past = ti.max(there - air[0], 0.0) / air[1]
        hidden = 1 - ti.exp(-ti.pow(past, THICKENS))
        blue = 0.0
        if there >= furthest:
            hidden = 1.0
            angle = start + (row + 0.5) / a_row
            blue = ti.math.clamp(angle / SKY_AT, 0.0, 1.0)
        high, wide = copies[0, 1], copies[0, 2]
        inside = ti.min(ti.min(x, wide - x), ti.min(y, high - y)) * cell
        hidden = ti.max(hidden, 1 - ti.pow(ti.math.clamp(inside / air[2], 0.0, 1.0), ENDS))
        colour = _vec3(0.0)
        if hidden < 1:
            x, y = x + deep * part * aside[column], y - deep * part * ahead[column]
            down = ti.math.clamp(ti.cast(ti.floor(y / BLOCK), ti.i32), 0, halved.shape[0] - 1)
            across = ti.math.clamp(ti.cast(ti.floor(x / BLOCK), ti.i32), 0, halved.shape[1] - 1)
            covers = ti.max(there / focal, deep / ACROSS) * CALMER
            level = ti.math.clamp(
                ti.log(covers / cell) / ti.log(2.0),
                ti.cast(-halved[down, across], ti.f32),
                ti.cast(copies.shape[0] - 1, ti.f32),
            )
            number = ti.cast(ti.floor(level), ti.i32)
            share = level - number
            colour = (1 - share) * _copy(
                ground, copies, close, sheets, places, number, x, y, down, across
            )
            if share > 0:
                colour += share * _copy(
                    ground, copies, close, sheets, places, number + 1, x, y, down, across
                )
        colour += (haze + (sky - haze) * blue - colour) * hidden
        whole = ti.cast(ti.math.clamp(ti.round(colour), 0.0, 255.0), ti.u32)
        shown[row, column] = whole[0] | (whole[1] << 8) | (whole[2] << 16)


@ti.func
def _smooth(
    shown: ti.template(), edge: ti.template(), row: ti.i32, column: ti.i32, rows: ti.i32
) -> _vec3:
    """`sight.smooth_edges` for one cell."""
    colour, share = _rgb(shown[row, column]), edge[row, column]
    if share != NO_EDGE:
        if share >= 0.5:
            behind = _rgb(shown[ti.min(row + 1, rows - 1), column])
            colour = colour * share + behind * (1 - share)
        else:
            colour = _rgb(shown[ti.max(row - 1, 0), column]) * share + colour * (1 - share)
    return colour


@ti.kernel
def _onto_the_screen(
    shown: ti.types.ndarray(dtype=ti.u32, ndim=2), edge: _Plane,
    frame: ti.types.ndarray(dtype=ti.u8, ndim=3), forward: _vec4, right: _vec3, up: _vec3,
    middle: _vec3, start: _vec3, rows: ti.i32, columns: ti.i32,
):  # fmt: skip
    height, width = frame.shape[0], frame.shape[1]
    for y, x in ti.ndrange(height, width):
        u, v = (x - middle[0]) / forward[3], (middle[1] - y) / forward[3]
        way = ti.Vector([forward[0], forward[1], forward[2]]) + u * right + v * up
        # Turned with the camera: what is aside of it, ahead of it and up.
        flat = ti.sqrt(way[0] * way[0] + way[1] * way[1])
        across = (ti.atan2(way[0], way[1]) - start[0]) * start[1] - 0.5
        down = (ti.atan2(way[2], flat) - start[2]) * middle[2] - 0.5
        left, low = ti.floor(across), ti.floor(down)
        colour = _vec3(0.0)
        for ny, nx in ti.static(ti.ndrange(2, 2)):
            row = ti.math.clamp(ti.cast(low, ti.i32) + ny, 0, rows - 1)
            column = ti.math.clamp(ti.cast(left, ti.i32) + nx, 0, columns - 1)
            share = (1 - ti.abs(across - left - nx)) * (1 - ti.abs(down - low - ny))
            for one in ti.static(range(ACROSS)):
                own = _smooth(shown, edge, row, column * ACROSS + one, rows)
                colour += own * share / ACROSS
        for channel in ti.static(range(3)):
            frame[y, x, channel] = ti.cast(
                ti.math.clamp(ti.round(colour[channel]), 0.0, 255.0), ti.u8
            )


@ti.kernel
def _highest_before(
    heights: _Plane, steps: _Reals, aside: _Reals, ahead: _Reals, before: _Reals, top: _Reals,
    eye: _vec3, start: ti.f32, a_row: ti.f32,
):  # fmt: skip
    for place in range(aside.shape[0]):
        highest = NOWHERE
        for step in range(steps.shape[0]):
            if steps[step] >= before[place]:
                break
            row = _row(heights, eye, steps[step], aside[place], ahead[place], start, a_row)
            highest = ti.max(highest, row)
        top[place] = highest


@ti.func
def _below(value: ti.f32) -> ti.f32:
    """The share of a bell curve below a value, in deviations."""
    x = ti.abs(value) * 0.70710678
    t = 1 / (1 + 0.47047 * x)
    beyond = t * (0.3480242 + t * (0.7478556 * t - 0.0958798)) * ti.exp(-x * x) / 2
    return ti.select(value > 0, 1 - beyond, beyond)


@ti.func
def _covered(here: _vec2, along: _vec2, first: ti.f32, last: ti.f32, soft: ti.f32) -> ti.f32:
    """How much of a pixel a piece of a line covers, from where it begins; half of its width goes
    from the `first` to the `last`."""
    part = ti.math.clamp(here.dot(along) / ti.max(along.dot(along), 1e-9), 0.0, 1.0)
    away = (here - part * along).norm()
    half = first * (1 - part) + last * part
    cover = ti.math.clamp(half - away + 0.5, 0.0, 1.0)
    if soft > 0:
        # What a blur leaves of a band, by how far its middle is.
        cover = _below((away + half) / soft) - _below((away - half) / soft)
    return cover


@ti.kernel
def _copied(
    source: ti.types.ndarray(dtype=ti.u8, ndim=3), copy: ti.types.ndarray(dtype=ti.u8, ndim=3),
    height: ti.i32, width: ti.i32,
):  # fmt: skip
    """The top left of one picture onto that of another."""
    for y, x, channel in ti.ndrange(height, width, 3):
        copy[y, x, channel] = source[y, x, channel]


@ti.kernel
def _lay(
    frame: ti.types.ndarray(dtype=ti.u8, ndim=3), mask: ti.types.ndarray(dtype=ti.i32, ndim=2),
    pieces: _Plane, colour: _vec3, share: ti.f32, soft: ti.f32, height: ti.i32, width: ti.i32,
):  # fmt: skip
    """One layer of a line, each piece from its x, y and half its width to those of its end."""
    for y, x in ti.ndrange(height, width):
        mask[y, x] = 0
    for n in range(pieces.shape[0]):
        one, two = ti.Vector([pieces[n, 0], pieces[n, 1]]), ti.Vector([pieces[n, 3], pieces[n, 4]])
        reach = ti.max(pieces[n, 2], pieces[n, 5]) + 1 + 3 * soft
        first = ti.max(ti.cast(ti.floor(ti.min(one, two) - reach), ti.i32), 0)
        last = ti.cast(ti.ceil(ti.max(one, two) + reach), ti.i32)
        for y in range(first[1], ti.min(last[1], height)):
            for x in range(first[0], ti.min(last[0], width)):
                cover = _covered(
                    ti.Vector([x + 0.5, y + 0.5]) - one, two - one, pieces[n, 2], pieces[n, 5], soft
                )
                # The highest whole number comes out the same in whatever order they are drawn.
                ti.atomic_max(mask[y, x], ti.cast(cover * _WHOLE, ti.i32))
    for y, x in ti.ndrange(height, width):
        cover = mask[y, x] / _WHOLE
        if cover > HARDLY:
            for channel in ti.static(range(3)):
                under = ti.cast(frame[y, x, channel], ti.f32)
                frame[y, x, channel] = ti.cast(
                    under + (colour[channel] - under) * cover * share + 0.5, ti.u8
                )


_WHOLE = 65535.0
# OpenCV's smooth strokes, which the processor draws, come out wider than asked by 0.7 to 1.2 pixels:
# half of that on each side.
_BROADER = 0.47
# Pieces no longer than this, so that none keeps one thread of the device busy for long.
_LONGEST = 32.0


def _beyond(layer: Layer) -> float:
    """How many pixels further than its line a layer goes."""
    return 1 + 3 * layer.soft


def _pieces(runs: Sequence[Stroke], size: tuple[int, int], more: float) -> Floats32:
    """Each piece of a line that comes near the frame, `more` pixels around it included."""
    ends = [np.column_stack([run.points, run.wide / 2 + _BROADER]) for run in runs]
    if not ends:
        return np.empty((0, 6), np.float32)
    one, two = (np.concatenate([at[part] for at in ends]) for part in (np.s_[:-1], np.s_[1:]))
    room = np.maximum(one[:, 2:], two[:, 2:]) + more
    low, high = np.minimum(one, two)[:, :2] - room, np.maximum(one, two)[:, :2] + room
    near = np.all((high > 0) & (low < size), axis=1)
    one, two = one[near], two[near]
    count = np.ceil(np.hypot(*(two - one)[:, :2].T) / _LONGEST).clip(1).astype(int)
    of = np.repeat(np.arange(len(one)), count)
    number = np.arange(len(of)) - np.repeat(np.cumsum(count) - count, count)
    way = (two - one)[of] / count[of, None]
    return np.hstack(
        [one[of] + way * number[:, None], one[of] + way * (number + 1)[:, None]]
    ).astype(np.float32)


def _box(pieces: Floats32, more: float) -> list[float]:
    """What pieces of a line cover: left, top, right, bottom."""
    ends = pieces.reshape(-1, 3)
    at, room = ends[:, :2], ends[:, 2:] + more
    return [*(at - room).min(axis=0).tolist(), *(at + room).max(axis=0).tolist()]


def _packed(pictures: list[Pixels]) -> np.ndarray:
    """Pictures one after the other, a colour in one number."""
    whole = np.empty(max(1, sum(each.shape[0] * each.shape[1] for each in pictures)), np.uint32)
    start = 0
    for picture in pictures:
        own = whole[start : start + picture.shape[0] * picture.shape[1]].reshape(picture.shape[:2])
        # A channel at a time: a map's ground is large, and nothing of it is needed twice.
        own[:] = picture[..., 2]
        for channel in (1, 0):
            own <<= 8
            own |= picture[..., channel]
        start += own.size
    return whole


def _table(pictures: list[Pixels], *more: list[int]) -> np.ndarray:
    """Where each begins, its rows and its columns, and what else is known of it."""
    sizes = [each.shape[0] * each.shape[1] for each in pictures]
    starts = np.cumsum([0, *sizes])[: len(sizes)]
    columns = [starts, [each.shape[0] for each in pictures], [each.shape[1] for each in pictures]]
    return np.array([*columns, *more], np.int32).T.copy()


class GpuGround:
    """A map's heights and ground on the device, drawn from wherever a camera stands.

    Made, used and released on the kernel thread."""

    def __init__(self, terrain: Terrain) -> None:
        self._grid = terrain.grid
        self._heights = self._up(terrain.heights)
        self._ground = self._up(_packed(list(terrain.copies)))
        self._copies = self._up(_table(list(terrain.copies)))
        self._up_close(terrain.close)
        self._between: tuple[ti.Ndarray, ...] = ()
        self._frame: ti.Ndarray | None = None
        self._mask: ti.Ndarray | None = None

    def _up_close(self, close: CloseUp | None) -> None:
        sheets = close.sheets if close is not None else []
        pictures = [sheet.picture for sheet in sheets]
        nothing = np.zeros((1, 1), np.int32)
        halved = close.blocks.halved if close is not None else nothing
        places = [sheet.places for sheet in sheets] or [nothing]
        self._close = self._up(_packed(pictures))
        table = _table(
            pictures,
            [sheet.side for sheet in sheets],
            [sheet.across for sheet in sheets],
            [len(sheet.places) for sheet in sheets],
        )
        self._sheets = self._up(table if sheets else np.zeros((1, 6), np.int32))
        self._places = self._up(np.concatenate(places))
        self._halved = self._up(halved.astype(np.int32))

    def _up(self, values: np.ndarray) -> ti.Ndarray:
        kinds = {"f": ti.f32, "u": ti.u32, "i": ti.i32}
        there = ti.ndarray(kinds[values.dtype.kind], shape=values.shape)
        there.from_numpy(np.ascontiguousarray(values))
        return there

    def _room_for(self, rows: int, columns: int) -> tuple[ti.Ndarray, ...]:
        """What is worked out between the steps: as large as the largest frame so far needs."""
        if self._between:
            high, wide = self._between[0].shape
            if rows <= high and columns <= wide:
                return self._between
            rows, columns = max(rows, high), max(columns, wide)
            self._between = ()
        self._between = tuple(
            ti.ndarray(kind, shape=(rows, columns)) for kind in (ti.f32, ti.f32, ti.u32)
        )
        return self._between

    def _frame_of(self, size: tuple[int, int, int]) -> ti.Ndarray:
        if self._frame is None or self._frame.shape != size:
            self._frame = ti.ndarray(ti.u8, shape=size)
        return self._frame

    def ground(self, scene: Scene) -> Pixels:
        sight, pose, cell = scene.sight, scene.pose, self._grid.cell
        away, edge, shown = self._room_for(sight.rows, sight.columns)
        frame = self._frame_of((pose.height, pose.width, 3))
        eye, aside, ahead = self._eye(sight), *self._ways(sight.turns())
        start, a_row = sight.angles[0], sight.a_row
        _march(
            self._heights, sight.steps, aside, ahead, away, edge, eye - _HALF, start, a_row,
            sight.rows,
        )  # fmt: skip
        _colour(
            away, shown, aside, ahead, self._ground, self._copies, self._close, self._sheets,
            self._places, self._halved, eye, float(sight.steps[-1]), cell, pose.focal,
            ti.Vector(scene.air), ti.Vector(scene.haze), ti.Vector(scene.sky), start, a_row,
            sight.rows,
        )  # fmt: skip
        (first, last), columns = sight.directions, sight.columns // ACROSS
        down = math.radians(pose.pitch)
        _onto_the_screen(
            shown, edge, frame,
            ti.Vector([0.0, math.cos(down), -math.sin(down), pose.focal]),
            ti.Vector([1.0, 0.0, 0.0]), ti.Vector([0.0, math.sin(down), math.cos(down)]),
            ti.Vector([pose.across, pose.down, a_row]),
            ti.Vector([first, columns / (last - first), start]), sight.rows, columns,
        )  # fmt: skip
        return np.asarray(frame.to_numpy(), np.uint8)

    def highest_before(self, sight: Sight, turns: Floats, before: Floats) -> Floats32:
        """The highest row the ground reaches in each direction, nearer than so many metres."""
        top = np.empty(len(turns), np.float32)
        _highest_before(
            self._heights, sight.steps, *self._ways(turns), before.astype(np.float32), top,
            self._eye(sight) - _HALF, sight.angles[0], sight.a_row,
        )  # fmt: skip
        return top

    def ink(self, frame: Pixels, layers: Sequence[Layer]) -> None:
        """Lay a line onto a frame. Only the box around it goes to the device and back."""
        high, wide = frame.shape[:2]
        lines = [(layer, _pieces(layer.runs, (wide, high), _beyond(layer))) for layer in layers]
        lines = [(layer, line) for layer, line in lines if len(line)]
        if not lines:
            return
        boxes = [_box(line, _beyond(layer)) for layer, line in lines]
        left, top = (max(0, math.floor(min(box[side] for box in boxes))) for side in (0, 1))
        right, bottom = (math.ceil(max(box[side] for box in boxes)) for side in (2, 3))
        there = np.s_[top : min(bottom, high), left : min(right, wide)]
        part = np.ascontiguousarray(frame[there])
        if self._mask is None or self._mask.shape != (high, wide):
            self._mask = ti.ndarray(ti.i32, shape=(high, wide))
        drawn = self._frame_of((high, wide, 3))
        size = part.shape[:2]
        _copied(part, drawn, *size)
        corner = np.array([left, top, 0, left, top, 0], np.float32)
        for layer, line in lines:
            _lay(
                drawn, self._mask, line - corner, ti.Vector(layer.colour), layer.share, layer.soft,
                *size,
            )  # fmt: skip
        _copied(drawn, part, *size)
        frame[there] = part

    def _eye(self, sight: Sight) -> ti.Vector:
        """In cells from the map's corner, but its height in metres."""
        (x, y, z), grid = sight.eye, self._grid
        return ti.Vector([(x - grid.x0) / grid.cell, (y - grid.y0) / grid.cell, z])

    def _ways(self, turns: Floats) -> tuple[Floats32, Floats32]:
        """The cells to the right and up the map for each metre in a direction."""
        cell = self._grid.cell
        return (np.sin(turns) / cell).astype(np.float32), (np.cos(turns) / cell).astype(np.float32)

    def release(self) -> None:
        """Free the device's memory now rather than whenever this is collected."""
        self._heights = self._ground = self._copies = self._close = self._sheets = None
        self._places = self._halved = self._frame = self._mask = None
        self._between = ()


# The middle of a cell, for heights are read between those.
_HALF = ti.Vector([0.5, 0.5, 0.0])
