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
  cells in where they stand, "grow" grows them from a little smaller, "slide" brings
  each one in across the way they are laid out, neighbours from opposite sides (side
  by side: top, bottom, top; stacked: left, right, left); each goes out the same way
  reversed;
* a slot of stills makes one gentle push, the app's photo move on a single picture
  (full picture at the start), inside every cell at once: each picture zooms within its
  box while the frame and the boxes stay where they are (only the grow entrance changes
  a box's size); a slot with a video holds, since its videos already move and a
  resampled video only loses sharpness.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import cv2
import numpy as np

from immich_memories.photos.renderer import KenBurnsParams, crop_window
from immich_memories.processing.shot_layout import CellBox
from immich_memories.processing.slot_timing import SlotTiming

__all__ = [
    "CellPose",
    "cell_pose",
    "cell_shift",
    "frame_view",
    "paint_cell",
    "viewed",
    "wash",
]

# Coming in, a cell is opaque halfway through; growing, it starts at this share of its box.
_OPAQUE_SHARE, _GROW_FROM = 0.5, 0.85
# The push on a slot of stills: the photo move's zoom, a little gentler.
_PUSH = KenBurnsParams(zoom_start=1.0, zoom_end=1.06, easing="ease-in-out")
# The wash is made on a frame this many times smaller, then blurred by 10 % of its long side:
# no shape is left, only colours and big light areas.
_WASH_SHRINK = 32
_WASH_SIGMA_SHARE = 0.10


@dataclass(frozen=True)
class CellPose:
    """Where a cell is: the share of its box it fills, its opacity, and how far it is
    out of the frame along its way in, as signed shares of that way (x, y)."""

    scale: float = 1.0
    opacity: float = 1.0
    away: tuple[float, float] = (0.0, 0.0)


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
    if timing.entrance == "slide":
        side, away = _side(index, stacked), 1 - progress
        return CellPose(away=(side[0] * away, side[1] * away))
    scale = _GROW_FROM + (1 - _GROW_FROM) * progress if timing.entrance == "grow" else 1.0
    return CellPose(scale, _clamped(progress / _OPAQUE_SHARE))


def cell_shift(pose: CellPose, box: CellBox, canvas: tuple[int, int]) -> tuple[int, int]:
    """The pose's way out of the frame in pixels (even, for 4:2:0), from the cell's box."""
    width, height = canvas
    reach = (
        box.x + box.width if pose.away[0] < 0 else width - box.x,
        box.y + box.height if pose.away[1] < 0 else height - box.y,
    )
    return (
        2 * round(pose.away[0] * reach[0] / 2),
        2 * round(pose.away[1] * reach[1] / 2),
    )


def frame_view(t: float, seconds: float, *, moving: bool) -> tuple[float, float, float]:
    """The share of the slot's frame on screen: its centre x, centre y and size."""
    if moving or seconds <= 0:
        return (0.5, 0.5, 1.0)
    return crop_window(_PUSH, min(1.0, max(0.0, t / seconds)))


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
    picture = cell
    if pose.scale < 1:
        size = (max(2, round(width * pose.scale)), max(2, round(height * pose.scale)))
        picture = cv2.resize(cell, size, interpolation=cv2.INTER_AREA)
        top, left = top + (height - size[1]) // 2, left + (width - size[0]) // 2
        height, width = size[1], size[0]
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


def viewed(plane: np.ndarray, view: tuple[float, float, float]) -> np.ndarray:
    """The plane's ``view`` (centre x, centre y, size as shares) enlarged back to the plane."""
    centre_x, centre_y, size = view
    if size >= 1:
        return plane
    height, width = plane.shape
    zoom = 1 / size
    matrix = np.array(
        [
            [zoom, 0, width / 2 - zoom * centre_x * width],
            [0, zoom, height / 2 - zoom * centre_y * height],
        ],
        dtype=np.float32,
    )
    return cv2.warpAffine(
        plane, matrix, (width, height), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REFLECT
    )
