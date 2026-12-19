"""What a shared slot (#2468) shows between and behind its cells, and how it moves.

Every cell moves exactly as the others do: one progress for the whole slot, the same
start frame, length and easing, so no cell runs ahead of another.

* around and between the cells, and around a cell on its way in, the slot shows its
  wash: each cell's own picture enlarged over its part of the frame and blurred until
  no shape is left, only its colours and big light areas, running into its
  neighbour's near the gap. It is made again for every frame, so it moves with videos;
* the cells come in over the incoming join and go out over the outgoing one, slowly
  under the join and faster past it, around the slot's budget rather than in it
  (`slot_timing`);
* each slot comes in one of `slot_timing.ENTRANCES`, picked per slot: "none" fades the
  cells in where they stand; "slide" brings each one in across the way they are laid
  out, neighbours from opposite sides (side by side: top, bottom, top; stacked: left,
  right, left); "drift" brings them the same ways from just `_DRIFT` of their own size
  away while they fade in; "parallax" slides them like "slide" while the picture in
  each runs the other way by up to `_PARALLAX` of the cell, settling as it lands. Each
  goes out the same way reversed;
* the frame, the gaps and the boxes never move: a photo cell carries the app's own
  move for a single photo, made for its cell (`generate_photos`), and a video plays.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import cv2
import numpy as np

from immich_memories.processing.shot_layout import CellBox
from immich_memories.processing.slot_timing import SlotTiming

__all__ = [
    "CellPose",
    "cell_pose",
    "cell_shift",
    "paint_cell",
    "wash",
]

# Fading in where it stands, a cell is opaque halfway through.
_OPAQUE_SHARE = 0.5
# A drifting cell comes from this share of its own size away; a parallax cell's picture
# runs against it by up to this share of the cell.
_DRIFT, _PARALLAX = 0.05, 0.07
# The wash is made on a frame this many times smaller, then blurred by 10 % of its long side:
# no shape is left, only colours and big light areas.
_WASH_SHRINK = 32
_WASH_SIGMA_SHARE = 0.10


@dataclass(frozen=True)
class CellPose:
    """Where a cell is: its opacity, how far along its way in it still is, as signed
    shares of that way (x, y), and the entrance whose way that is (a slide's or a
    parallax's way runs to the frame's edge, a drift's only `_DRIFT` of the cell)."""

    opacity: float = 1.0
    away: tuple[float, float] = (0.0, 0.0)
    entrance: str = "none"


def _clamped(value: float) -> float:
    return min(1.0, max(0.0, value))


def _side(index: int, stacked: bool) -> tuple[int, int]:
    """The side cell ``index`` slides in from: across the way the cells are laid out,
    each from the opposite side to its neighbour. Side by side, the first from the top
    and the next from the bottom; stacked, the first from the left, the next from the
    right."""
    toward = -1 if index % 2 == 0 else 1
    return (toward, 0) if stacked else (0, toward)


def cell_pose(index: int, t: float, timing: SlotTiming, *, stacked: bool = False) -> CellPose:
    """Cell ``index`` at ``t`` seconds into the slot: every cell at the same progress."""
    progress = timing.progress(t)
    if timing.entrance == "none":
        return CellPose(_clamped(progress / _OPAQUE_SHARE))
    side, away = _side(index, stacked), 1 - progress
    opacity = progress if timing.entrance == "drift" else 1.0
    return CellPose(opacity, (side[0] * away, side[1] * away), timing.entrance)


def cell_shift(pose: CellPose, box: CellBox, canvas: tuple[int, int]) -> tuple[int, int]:
    """The pose's way in pixels (even, for 4:2:0) from the cell's box: out of the frame,
    or for a drift a short way off its box."""
    width, height = canvas
    reach = (
        (box.width * _DRIFT, box.height * _DRIFT)
        if pose.entrance == "drift"
        else (
            box.x + box.width if pose.away[0] < 0 else width - box.x,
            box.y + box.height if pose.away[1] < 0 else height - box.y,
        )
    )
    return (
        2 * round(pose.away[0] * reach[0] / 2),
        2 * round(pose.away[1] * reach[1] / 2),
    )


def _zones(boxes: Sequence[CellBox], size: int, across: bool, canvas: int) -> list[int]:
    """Where each cell's part of the wash starts and ends along the layout, on a grid of
    ``size``: the frame split halfway across each gap between two cells."""
    edges = [0]
    for box, following in zip(boxes, boxes[1:], strict=False):
        end = box.x + box.width if across else box.y + box.height
        start = following.x if across else following.y
        edges.append(round((end + start) / 2 / canvas * size))
    edges.append(size)
    return edges


def wash(cells: Sequence[np.ndarray], boxes: Sequence[CellBox], target: np.ndarray) -> None:
    """Fill ``target`` with each cell's own plane enlarged over its part of the frame (its
    box and the frame around it, to halfway across each gap), blurred to colour fields
    that run into each other only near the gaps.

    The pictures and the blur happen on a frame `_WASH_SHRINK` times smaller; only the
    enlarged result touches full size, written straight into ``target``.
    """
    height, width = target.shape
    small = (max(4, width // _WASH_SHRINK), max(4, height // _WASH_SHRINK))
    across = len(boxes) < 2 or boxes[0].y == boxes[1].y
    canvas = max(box.x + box.width for box in boxes) + boxes[0].x
    if not across:
        canvas = max(box.y + box.height for box in boxes) + boxes[0].y
    edges = _zones(boxes, small[0] if across else small[1], across, canvas)
    parts = np.empty((small[1], small[0]), np.float32)
    for cell, start, end in zip(cells, edges[:-1], edges[1:], strict=True):
        end = max(end, start + 1)
        zone = (end - start, small[1]) if across else (small[0], end - start)
        picture = cv2.resize(cell, zone, interpolation=cv2.INTER_AREA).astype(np.float32)
        if across:
            parts[:, start:end] = picture
        else:
            parts[start:end, :] = picture
    sigma = max(small) * _WASH_SIGMA_SHARE
    blurred = cv2.GaussianBlur(parts, (0, 0), sigma, borderType=cv2.BORDER_REFLECT)
    cv2.resize(
        np.rint(blurred).astype(target.dtype),
        (width, height),
        dst=target,
        interpolation=cv2.INTER_LINEAR,
    )


def _against(cell: np.ndarray, pose: CellPose) -> np.ndarray:
    """A parallax cell's picture on its way, run against the cell: shown through an
    enlargement of up to `_PARALLAX`, off centre the other way from where the cell comes
    from, both settling to the plain picture as the cell lands."""
    amount = max(abs(pose.away[0]), abs(pose.away[1]))
    if amount <= 0:
        return cell
    height, width = cell.shape
    zoom = 1 + _PARALLAX * amount
    larger = cv2.resize(
        cell, (round(width * zoom), round(height * zoom)), interpolation=cv2.INTER_LINEAR
    )
    spare_y, spare_x = larger.shape[0] - height, larger.shape[1] - width
    top = round(spare_y / 2 * (1 + np.sign(pose.away[1])))
    left = round(spare_x / 2 * (1 + np.sign(pose.away[0])))
    return larger[top : top + height, left : left + width]


def paint_cell(
    target: np.ndarray,
    cell: np.ndarray,
    box: CellBox,
    pose: CellPose,
    scale: int,
    shift: tuple[int, int] = (0, 0),
) -> None:
    """Draw one cell's plane (at plane ``scale``) into its box, as ``pose`` has it,
    moved by ``shift`` pixels and cut at the frame's edges."""
    if pose.opacity <= 0:
        return
    top, left = (box.y + shift[1]) // scale, (box.x + shift[0]) // scale
    height, width = cell.shape
    picture = _against(cell, pose) if pose.entrance == "parallax" else cell
    y0, x0 = max(top, 0), max(left, 0)
    y1, x1 = min(top + height, target.shape[0]), min(left + width, target.shape[1])
    if y0 >= y1 or x0 >= x1:
        return
    shown = picture[y0 - top : y1 - top, x0 - left : x1 - left]
    region = target[y0:y1, x0:x1]
    if pose.opacity >= 1:
        region[:] = shown
        return
    mixed = region.astype(np.float32) * (1 - pose.opacity) + shown.astype(np.float32) * pose.opacity
    region[:] = np.rint(mixed).astype(region.dtype)
