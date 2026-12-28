"""The join behind something that crosses the lens: a pole, a car, somebody walking by.

It is really there, in the first shot, and hides the change: in front of it the first shot goes
on, behind it the next one is already there.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import numpy as np

from immich_memories.processing.join_canvas import Canvas, covering, softened, store
from immich_memories.processing.join_drawings import JoinDrawing

__all__ = ["Crossing"]


class Crossing(JoinDrawing):
    """`track` is the thing's two edges, frame by frame: rows of (when, the edges it leads with,
    the edges it trails with). When is in thirtieths of a second from the cut; each edge is x, as
    shares of the picture, at heights evenly spaced from its top to its bottom, and lies outside
    0 to 1 where the thing is still, or already, out of the picture.

    Nothing here is the seed's: where the thing is on the picture decides all of it.
    """

    def __init__(self, canvas: Canvas, options: Mapping[str, Any]) -> None:
        super().__init__(canvas, options)
        self._place, _ = options["places"]
        track = sorted(options["track"], key=lambda row: float(row[0]))
        self._when = np.array([float(row[0]) for row in track])
        edges = np.array([[row[1], row[2]] for row in track], np.float64)
        if (
            edges.ndim != 3
            or len(edges) < 2
            or edges.shape[2] < 2
            or np.any(np.diff(self._when) <= 0)
        ):
            raise ValueError("A crossing needs two edges at two heights or more")
        self._edges = edges
        self._side = 1 if (edges[:, 1] - edges[:, 0]).mean() > 0 else -1
        # The thing has to come in and go out, or the change would be seen.
        first, last = (
            self._gone(self._edges_at(self._when[0])),
            self._gone(self._edges_at(self._when[-1])),
        )
        if first is not False or last is not True:
            raise ValueError("The crossing doesn't pass the whole picture")

    def draw(self, before, after, at, out):
        if at <= self._when[0] or at >= self._when[-1]:
            return before if at <= self._when[0] else after
        lead, trail = self._edges_at(at)
        passed = self._gone((lead, trail))
        if passed is not None:
            return after if passed else before
        canvas, scale = self.canvas, self.canvas.scale
        across = np.arange(canvas.width, dtype=np.float32)[None] + 0.5
        middle = ((lead + trail) / 2)[:, None].astype(np.float32)
        past = (across - middle) * self._side
        half = (np.abs(trail - lead) / 2)[:, None].astype(np.float32)
        behind = np.clip(past / (3 * scale) + 0.5, 0, 1)
        # Half a step inside its edges: what is beside it belongs to the first shot only.
        thing = np.clip((half - np.abs(past)) / (1.5 * scale), 0, 1)
        # The light of the next picture falls a little on the edge it trails with.
        lit = 0.1 * softened(np.clip(past / (60 * scale), 0, 1) * thing, 2 * scale)
        for a, b, target in zip(*map(canvas.planes, (before, after, out)), strict=True):
            old, new = a.astype(np.float32), b.astype(np.float32)
            wash = softened(new, 40 * scale * a.shape[1] / canvas.width)
            thing_shown = old + (wash.reshape(a.shape) - old) * covering(lit, a)
            around = old + (new - old) * covering(behind, a)
            store(around + (thing_shown - around) * covering(thing, a), target)
        return out

    def _edges_at(self, at: float) -> tuple[np.ndarray, np.ndarray]:
        """Both edges in pixels, for every row of the frame."""
        view, size = self._place(at), (self.canvas.width, self.canvas.height)
        n = int(np.clip(np.searchsorted(self._when, at) - 1, 0, len(self._when) - 2))
        share = (at - self._when[n]) / (self._when[n + 1] - self._when[n])
        edges = self._edges[n] + (self._edges[n + 1] - self._edges[n]) * share
        heights = np.linspace(0, 1, edges.shape[1])
        rows = np.arange(size[1]) + 0.5
        lead, trail = (
            _carried_on(rows, view.onto(np.column_stack([edge, heights]), size)) for edge in edges
        )
        return lead, trail

    def _gone(self, edges: tuple[np.ndarray, np.ndarray]) -> bool | None:
        """Whether the thing has left the frame (True), hasn't come (False), or is on it (None)."""
        ahead, last = (edge if self._side < 0 else self.canvas.width - edge for edge in edges)
        if ahead.max() <= 0:
            return False
        return True if last.min() >= self.canvas.width else None


def _carried_on(rows: np.ndarray, points: np.ndarray) -> np.ndarray:
    """x at every row, along the points and straight on past both ends."""
    x, y = points.T
    inside = np.interp(rows, y, x)
    above, below = (x[1] - x[0]) / (y[1] - y[0]), (x[-1] - x[-2]) / (y[-1] - y[-2])
    return inside + np.minimum(rows - y[0], 0) * above + np.maximum(rows - y[-1], 0) * below
