"""What stands in a corner of a map: a few figures, and small graphs of those that change along
the way. All of the graphs share one distance, so a climb and the speed it cost stand over each
other, and each draws itself as the point goes.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

import cv2
import numpy as np

from immich_memories.route_map.buckets import STEPS, Buckets
from immich_memories.route_map.grounds import EVERY, Look, Mark, draw_beads, spread
from immich_memories.route_map.highlights import Highlight
from immich_memories.route_map.ink import (
    SHADES_WITHIN,
    Pixels,
    Shares,
    Stroke,
    Text,
    lay,
    runs_of,
    stroke,
)
from immich_memories.route_map.marks import point
from immich_memories.route_map.series import Measured, Series
from immich_memories.route_map.splits import Split
from immich_memories.route_map.words import BELOW, LEADING, MARGIN, Corner, in_corner
from immich_memories.titles.map_colours import Colour, MapInk
from immich_memories.titles.map_pins import Box
from immich_memories.tracks.line import Floats

__all__ = ["Block", "Graph", "Row"]

# In pixels of a frame 1080 on its short side: how large a graph is, and the room around it.
_WIDE, _TALL, _BEFORE, _AFTER = 420, 84, 8, 26
_LINE, _RIM, _POINT = 6.0, 2.2, 0.62
# How thick the line of a ground is, as thick as the way on the map.
_STRIP = 9.5
# How much of the ink lies under the line.
_UNDER = 0.20
# The whole height of a graph is at least this share of the middle value: an even pace is flat.
_LEAST = 0.4
# A bar as low as the slowest part, and the room between two, in pixels and at most.
_LOWEST_BAR, _APART, _APART_AT_MOST = 0.25, 5.0, 0.3
# How tall the bar of the zones is, in pixels.
_ZONES_TALL = 30.0
# How often along the way the figures are tried for the widest of them.
_TRIED = 24


@dataclass(frozen=True)
class Graph:
    """The curve of something along the way, from 0 at its lowest to 1."""

    along: Floats = field(repr=False)
    shares: Floats = field(repr=False)
    # A height stands on the ground under it. Under an effort that goes up and down the same
    # would be a box.
    filled: bool = True
    # The shades of the way, for the graph that explains them.
    buckets: Buckets | None = None
    what: Measured | None = None
    # In place of the curve: a bar for each part of the way, and its height.
    bars: Sequence[tuple[Split, float]] = ()
    # In place of the curve: the share of the time in each zone, the easiest first.
    zones: Sequence[float] = ()

    @classmethod
    def of(
        cls, series: Series, buckets: Buckets | None = None, splits: Sequence[Split] = ()
    ) -> Graph:
        told = np.array([split.mean for split in splits]) if splits else series.values
        low, high = float(told.min()), float(told.max())
        # A height is measured from anywhere; for the rest nothing is nothing.
        least = _LEAST * float(np.median(series.values)) if series.from_nothing else 1.0
        if high - low < least:
            low, high = (low + high - least) / 2, (low + high + least) / 2
        shares = (series.values - low) / (high - low)
        bars = [
            (split, _LOWEST_BAR + (1 - _LOWEST_BAR) * (split.mean - low) / (high - low))
            for split in splits
        ]
        return cls(series.along, shares, not series.from_nothing, buckets, series.what, bars)


@dataclass(frozen=True)
class Row:
    """A figure as the point goes, for how far along it is, what stands there in the end, and the
    graph under both. A graph stays unless the end tells of something else in its place."""

    going: Callable[[float], str] | None = field(default=None, repr=False)
    total: str = ""
    graph: Graph | None = field(default=None, repr=False)
    stays: bool = True
    # In place of a graph: the way from its start to its finish, with the ground it tells of. It
    # is the key to the marks on the map as well.
    ground: Sequence[Mark] = ()


class Block:
    """Rows in a corner of a frame."""

    def __init__(
        self, rows: Sequence[Row], length: float, size: tuple[int, int], corner: Corner
    ) -> None:
        self.rows, self._length, self._size, self._corner = rows, length, size, corner
        self._unit = min(size) / 1080
        self._tops, self._under = self._laid_out()

    @property
    def box(self) -> Box | None:
        """All that is ever written or drawn here."""
        tried = [self.told(metre) for metre in np.linspace(0.0, self._length, _TRIED)]
        boxes: list[tuple[float, ...]] = [
            line.box for lines in (*tried, self.totals()) for line in lines if line.words
        ]
        boxes += [
            self._graph_box(number) for number, row in enumerate(self.rows) if self._tall(row)
        ]
        if not boxes:
            return None
        every = np.array(boxes, float)
        return Box(*every[:, :2].min(axis=0).tolist(), *every[:, 2:].max(axis=0).tolist())

    def told(self, along: float) -> list[Text]:
        """The figures where the point is, a line for each row, empty where it has none."""
        return self._lines([row.going(along) if row.going else "" for row in self.rows])

    def totals(self) -> list[Text]:
        """The figures of the whole way."""
        return self._lines([row.total for row in self.rows])

    def draw(
        self,
        frame: Pixels,
        along: float,
        ink: MapInk,
        shares: Callable[[Row], float],
        parts: Sequence[Highlight] = (),
    ) -> None:
        """The graphs up to the point, each with how much of it shows and the `parts` that are
        marked on the way."""
        for number, row in enumerate(self.rows):
            if row.ground and (share := shares(row)) > 0:
                self._strip(frame, row.ground, self._graph_box(number), along, ink, share)
            if row.graph is not None and (share := shares(row)) > 0:
                own = [part for part in parts if part.what is row.graph.what]
                self._draw(frame, row.graph, self._graph_box(number), along, ink, share, own)

    def _strip(
        self,
        frame: Pixels,
        ground: Sequence[Mark],
        box: Box,
        along: float,
        ink: MapInk,
        share: float,
    ) -> None:
        """The way as one straight line up to the point, marked as it is on the map."""
        middle, wide = (box.top + box.bottom) / 2, _STRIP * self._unit
        a_metre = (box.right - box.left) / self._length

        def piece(since: float, until: float) -> Floats:
            return np.array([(box.left + metre * a_metre, middle) for metre in (since, until)])

        def draw(points: Floats, thick: float, colour: Colour) -> None:
            stroke(frame, [Stroke(points, np.full(2, thick))], colour, share)

        whole = piece(0.0, max(along, 1.0))
        draw(whole, wide + 2 * _RIM * self._unit, ink.rim)
        draw(whole, wide, ink.line)
        for since, until, look in ground:
            if (until := min(until, along)) <= since:
                continue
            if look is not Look.STONES:
                draw(piece(since, until), SHADES_WITHIN * wide, ink.marked)
            if look is not Look.BRIGHT:
                every = EVERY * wide / a_metre
                metres, _ = spread(since, until, every, 1.0)
                at = np.column_stack((box.left + metres * a_metre, np.full(len(metres), middle)))
                draw_beads(frame, at, np.full(len(at), wide), look, ink, share)

    def _draw(
        self,
        frame: Pixels,
        graph: Graph,
        box: Box,
        along: float,
        ink: MapInk,
        share: float,
        parts: Sequence[Highlight],
    ) -> None:
        if graph.bars:
            self._bars(frame, graph.bars, box, along, ink, share)
            return
        if graph.zones:
            self._zones(frame, graph.zones, box, along, ink, share)
            return
        inside = graph.along < along
        metres = np.append(graph.along[inside], along)
        shares = np.append(graph.shares[inside], np.interp(along, graph.along, graph.shares))
        points = np.column_stack(
            (
                box.left + metres / self._length * (box.right - box.left),
                box.bottom - shares * (box.bottom - box.top),
            )
        )
        if len(points) > 1:
            if graph.filled:
                floor = box.bottom + _LINE * self._unit
                ends = [(points[-1, 0], floor), (points[0, 0], floor)]
                _fill(frame, np.vstack((points, ends)), ink.line, _UNDER * share)
            for wide, colour in ((_LINE + 2 * _RIM, ink.rim), (_LINE, ink.line)):
                line = Stroke(points, np.full(len(points), wide * self._unit))
                stroke(frame, [line], colour, share)
            for part in parts:
                inside = (metres >= part.since) & (metres <= part.until)
                within = np.full(len(points), _LINE * SHADES_WITHIN * self._unit)
                stroke(frame, runs_of(points, within, inside), ink.marked, share)
            if graph.buckets is not None:
                steps = graph.buckets.at(metres)
                wide_enough = np.full(len(points), _LINE * SHADES_WITHIN * self._unit)
                for step, shade in enumerate(ink.steps(STEPS)):
                    stroke(frame, runs_of(points, wide_enough, steps == step), shade, share)
        point(frame, points[-1], _POINT * self._unit, ink, share)

    def _bars(
        self,
        frame: Pixels,
        bars: Sequence[tuple[Split, float]],
        box: Box,
        along: float,
        ink: MapInk,
        share: float,
    ) -> None:
        """Each bar fills as the point passes its part of the way."""
        a_metre = (box.right - box.left) / self._length
        shades, rim = ink.steps(STEPS), _RIM * self._unit
        for split, tall in bars:
            until = min(split.until, along)
            if until <= split.since:
                break
            wide = (split.until - split.since) * a_metre
            apart = min(_APART * self._unit, _APART_AT_MOST * wide)
            left = box.left + split.since * a_metre
            right = max(left + 1.0, box.left + until * a_metre - apart)
            top = box.bottom - tall * (box.bottom - box.top)
            for out, colour in ((rim, ink.rim), (0.0, shades[split.step])):
                _fill(frame, _corners(left, top, right, box.bottom, out), colour, share)

    def _zones(
        self,
        frame: Pixels,
        zones: Sequence[float],
        box: Box,
        along: float,
        ink: MapInk,
        share: float,
    ) -> None:
        """One bar that opens as the point goes, from the easiest to the hardest."""
        middle, half = (box.top + box.bottom) / 2, _ZONES_TALL * self._unit / 2
        wide = (box.right - box.left) * min(along / self._length, 1.0)
        rim = _RIM * self._unit
        ends = box.left + np.append(0.0, np.cumsum(zones)) * wide
        if wide < 1.0:
            return
        whole = _corners(box.left, middle - half, box.left + wide, middle + half, rim)
        _fill(frame, whole, ink.rim, share)
        for left, right, shade in zip(ends[:-1], ends[1:], ink.steps(len(zones)), strict=True):
            if right - left >= 1.0:
                _fill(frame, _corners(left, middle - half, right, middle + half), shade, share)

    def _laid_out(self) -> tuple[list[float], list[float]]:
        """Where the lines of the rows start, from the top, and where their letters end."""
        # As large as words without graphs, and at the same place.
        plain = in_corner(["0"] * len(self.rows), self._size, (self._corner[0], True))
        tops, under, down = [], [], 0.0
        for row, line in zip(self.rows, plain, strict=True):
            tops.append(line.at[1] + down)
            under.append(tops[-1] + LEADING * line.size)
            down += self._tall(row)
        if not self._corner[1] and tops:
            last = under[-1] + self._tall(self.rows[-1])
            lower = self._size[1] - BELOW * self._unit - last
            tops, under = ([each + lower for each in these] for these in (tops, under))
        return tops, under

    def _tall(self, row: Row) -> float:
        """The room under a row's figure for what is drawn there."""
        drawn = _STRIP if row.ground else _TALL if row.graph else 0.0
        return (_BEFORE + drawn + _AFTER) * self._unit if drawn else 0.0

    def _lines(self, words: Sequence[str]) -> list[Text]:
        placed = in_corner([each or "0" for each in words], self._size, self._corner)
        return [
            line._replace(words=said, at=(line.at[0], top))
            for line, said, top in zip(placed, words, self._tops, strict=True)
        ]

    def _graph_box(self, number: int) -> Box:
        margin, wide = MARGIN * self._unit, _WIDE * self._unit
        left = self._size[0] - margin - wide if self._corner[0] else margin
        top = self._under[number] + _BEFORE * self._unit
        tall = _STRIP if self.rows[number].ground else _TALL
        return Box(left, top, left + wide, top + tall * self._unit)


def _corners(left: float, top: float, right: float, bottom: float, out: float = 0.0) -> Floats:
    left, top, right, bottom = left - out, top - out, right + out, bottom + out
    return np.array([(left, top), (right, top), (right, bottom), (left, bottom)])


def _fill(frame: Pixels, corners: Floats, colour: Colour, share: float) -> None:
    left, top = np.floor(corners.min(axis=0)).astype(int).tolist()
    right, bottom = np.ceil(corners.max(axis=0)).astype(int).tolist()
    mask = np.zeros((bottom - top + 1, right - left + 1), np.uint8)
    at = np.round((corners - (left, top)) * 16).astype(np.int32)
    cv2.fillPoly(mask, [at], 255, cv2.LINE_AA, 4)
    covers: Shares = np.asarray(mask, np.float32) / np.float32(255)
    lay(frame, covers, colour, (left, top), share)
