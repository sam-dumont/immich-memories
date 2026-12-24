"""Shots of the canvas's other shape share one slot, side by side or stacked (#2468).

A portrait shot alone on a landscape canvas is a narrow sharp strip between two
bands: a 9:16 video covers 31.6 % of a 16:9 frame. Two or three neighbouring
portrait shots of one moment fill it together instead, each in its own cell; on a
portrait canvas, landscape shots stack the same way.

Which shots share a slot:

* neighbours in the film's order only: pairing never moves a shot, so the film stays
  in capture order;
* each of the canvas's other shape (portrait on a landscape canvas, landscape on a
  portrait one), from one occasion: the same day, and close in time (one moment's
  10 minutes), at the same place (within one moment's 2 km) or with a person in
  common. Selection keeps one shot per moment, so neighbours of the very same
  moment are rare; the day's same place or same people is what makes them belong
  together on one screen;
* lengths that hold together. The slot lasts as long as its longest shot, so a
  still stretches to it, a video at most a quarter shorter than the other holds its
  last frame for the rest, and a video beside a still runs at most twice the
  still's own time;
* never two takes of one picture: a shot the duplicate review reads as a repeat of
  its neighbour (its preview hash or scene print, `repeats`) stays alone;
* three before two: a third of a 16:9 frame is close to 9:16, so three phone
  shots fill it with almost no crop; two cells are wider, and their shots are
  cropped to fill them;
* a minority of the film: at most one page in six (`SHARED_PAGE_SHARE`) is a
  shared slot, spread across the film when more could be.

Every cell is filled: a shot is cropped to its cell (a still around its faces, a
video about its centre), never shown with bars or a blurred fill inside it; a shot
whose crop would cut a face stays alone. A frame of the slot's colour wash
(`slot_motion`) runs around the cells and between them.

The film's `fit` look asks for the plain frame with black bars, so it pairs nothing.
A shot left alone takes the film's look as before.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from itertools import pairwise, starmap
from typing import Protocol, TypeVar

from immich_memories.analysis.corpus.moment_grouping import (
    MOMENT_RADIUS_METRES,
    MOMENT_WINDOW_MINUTES,
    metres_between,
)
from immich_memories.processing.join_policy import ShotFacts
from immich_memories.processing.output_canvas import Orientation, turned_to
from immich_memories.processing.screen_fill import FilmLook, ScreenShot
from immich_memories.processing.slot_timing import looking_seconds

__all__ = [
    "SHARED_PAGE_SHARE",
    "CellBox",
    "FilmScreen",
    "LayoutShot",
    "SharedSlot",
    "ShotLayout",
    "cell_boxes",
    "grouped",
    "may_share",
    "other_shape",
    "pairable",
    "plan_shot_layout",
]


class _Identified(Protocol):
    @property
    def asset_id(self) -> str: ...


_Shot = TypeVar("_Shot", bound=_Identified)

# At most this share of the film's pages (a shot alone, or a shared slot) is a shared
# slot. One in six sits inside the 15 to 20 % asked for: at the usual four or five
# seconds a page, a shared slot comes about every half minute, often enough to be part of
# the film's rhythm and rare enough to stay an accent.
SHARED_PAGE_SHARE = 1 / 6

# Two videos share a slot when the shorter one runs at least this share of the longer.
_VIDEO_LENGTH_SHARE = 0.75
# A video beside a still runs at most this many times the still's own hold.
_VIDEO_OVER_STILL = 2.0
# A face may reach this share of the frame past a video's crop: a hairline, not a cut.
_FACE_SLACK = 0.01
# A still's crop keeps this much of a face's size as air on each side of it, as
# `photos.ken_burns_moves.with_air` pads the faces it frames.
_FACE_AIR = 0.5
# The frame of wash around the cells, as a share of the canvas's short side; between two
# cells it is twice that, each cell's own frame side by side.
_FRAME_SHARE = 0.02


@dataclass(frozen=True, slots=True)
class LayoutShot:
    """What the layout reads about one shot of the cut, in the film's order."""

    asset_id: str
    width: int
    height: int
    seconds: float
    moving: bool
    facts: ShotFacts = ShotFacts()
    people: frozenset[str] = frozenset()
    # Faces as (left, top, right, bottom) shares of the frame, read for shots of the
    # canvas's other shape.
    faces: tuple[tuple[float, float, float, float], ...] = ()
    # Shots of the cut this one repeats (the duplicate review's own reading): never in
    # one slot with it.
    repeats: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class FilmScreen:
    """The film's canvas and look, known before selection so it can count shared slots."""

    canvas: tuple[int, int]
    look: str
    # The film's fade, in seconds: a slot's cells move over its joins (`slot_timing`).
    join: float = 0.5
    # With the film's orientation left automatic, the orientation a tie keeps; None when
    # the canvas is fixed. The canvas then turns the way the cut's pictures fill more of
    # it (`screen_fill`), and the run renders on the canvas selection turned to.
    turns: Orientation | None = None
    # Who the film is about, by name: a still's crop keeps their faces.
    subjects: tuple[str, ...] = ()

    @property
    def film_look(self) -> FilmLook:
        """How a picture of another shape meets the canvas."""
        return FilmLook(self.look, self.subjects)

    def canvas_for(self, shots: Sequence[ScreenShot]) -> tuple[int, int]:
        """The canvas these shots will be shown on."""
        if self.turns is None:
            return self.canvas
        return turned_to(self.canvas, shots, self.film_look, self.turns)


@dataclass(frozen=True, slots=True)
class CellBox:
    """Where one shot of a shared slot sits on the canvas, in pixels."""

    x: int
    y: int
    width: int
    height: int


@dataclass(frozen=True, slots=True)
class SharedSlot:
    """Two or three neighbouring shots on screen together, for the longest one's time."""

    asset_ids: tuple[str, ...]
    seconds: float
    # Seconds its cells hold in place at least, to look at every photo in it.
    looking: float = 0.0

    @classmethod
    def of(cls, shots: Iterable[tuple[str, float, bool]]) -> SharedSlot:
        """The slot of these (asset, seconds, moving) shots. Selection, the preview and
        every render make theirs here, so they give it the same time."""
        shots = tuple(shots)
        return cls(
            tuple(asset_id for asset_id, _, _ in shots),
            max(seconds for _, seconds, _ in shots),
            looking_seconds((seconds, moving) for _, seconds, moving in shots),
        )


@dataclass(frozen=True)
class ShotLayout:
    """The film's shared slots on its canvas. An empty one leaves every shot alone."""

    canvas: tuple[int, int]
    slots: tuple[SharedSlot, ...] = ()

    def slot_of(self, asset_id: str) -> SharedSlot | None:
        """The slot a shot shares, or None for a shot on its own."""
        return next((slot for slot in self.slots if asset_id in slot.asset_ids), None)

    def cell_of(self, asset_id: str) -> CellBox | None:
        """The cell a shot fills, or None for a shot that fills the canvas."""
        slot = self.slot_of(asset_id)
        if slot is None:
            return None
        return cell_boxes(self.canvas, len(slot.asset_ids))[slot.asset_ids.index(asset_id)]

    def identity(self, asset_id: str) -> dict[str, object] | None:
        """What preparation renders differently for a shot in a slot, as plain values."""
        cell, slot = self.cell_of(asset_id), self.slot_of(asset_id)
        if cell is None or slot is None:
            return None
        # A still in a cell is cropped to fill it and holds still.
        return {
            "cell": [cell.width, cell.height],
            "seconds": slot.seconds,
            "settled": slot.looking,
            "fill": "crop to fill, moving for the longest slot",
        }

    def screen_seconds(
        self,
        shots: Iterable[tuple[str, float]],
        extra: Mapping[SharedSlot, float] | None = None,
    ) -> float:
        """Seconds these (asset, length) shots take on screen: a slot counts its longest
        once, plus its ``extra`` for its cells' way in and out."""
        total = 0.0
        longest: dict[SharedSlot, float] = {}
        for asset_id, seconds in shots:
            slot = self.slot_of(asset_id)
            if slot is None:
                total += seconds
            else:
                longest[slot] = max(longest.get(slot, 0.0), seconds)
        extra = extra or {}
        return total + sum(seconds + extra.get(slot, 0.0) for slot, seconds in longest.items())


def grouped(shots: Sequence[_Shot], slots: Iterable[Sequence[str]]) -> list[list[_Shot]]:
    """The shots in order, each slot's neighbours in one group and every other shot alone.

    A slot whose partners are gone (a source that failed to prepare, a shot the budget
    let go) leaves the shot that is left on its own.
    """
    slot_of = {asset_id: tuple(slot) for slot in slots for asset_id in slot}
    groups: list[list[_Shot]] = []
    for shot in shots:
        slot = slot_of.get(shot.asset_id)
        if groups and slot is not None and slot_of.get(groups[-1][-1].asset_id) == slot:
            groups[-1].append(shot)
        else:
            groups.append([shot])
    return groups


def cell_boxes(canvas: tuple[int, int], count: int) -> tuple[CellBox, ...]:
    """``count`` cells across a landscape canvas, or down a portrait one, in a frame.

    Cells keep even sides and offsets, since every frame travels as 4:2:0. A frame of
    about 2 % of the short side runs around them and twice that between them (it shows
    the slot's wash, never black); what rounding leaves over widens the last cells by
    two pixels each.
    """
    width, height = canvas
    across = width >= height
    long_side, short_side = (width, height) if across else (height, width)
    frame = max(2, 2 * round(short_side * _FRAME_SHARE / 2)) if _FRAME_SHARE > 0 else 0
    gap = 2 * frame
    inner = long_side - 2 * frame - (count - 1) * gap
    cell = inner // count // 2 * 2
    wider = (inner - count * cell) // 2
    sizes = [cell + (2 if index >= count - wider else 0) for index in range(count)]
    offsets = [frame + sum(sizes[:index]) + index * gap for index in range(count)]
    depth = short_side - 2 * frame
    if across:
        return tuple(
            CellBox(offset, frame, size, depth) for offset, size in zip(offsets, sizes, strict=True)
        )
    return tuple(
        CellBox(frame, offset, depth, size) for offset, size in zip(offsets, sizes, strict=True)
    )


def other_shape(shot: LayoutShot, canvas: tuple[int, int]) -> bool:
    """Whether a shot is portrait on a landscape canvas, or landscape on a portrait one."""
    width, height = canvas
    if shot.width <= 0 or shot.height <= 0 or width == height:
        return False
    return shot.height > shot.width if width > height else shot.width > shot.height


def _one_occasion(before: LayoutShot, after: LayoutShot) -> bool:
    """The same day, and close in time, at the same place or with someone in common."""
    first, second = before.facts, after.facts
    if first.day is None or first.day != second.day:
        return False
    if before.people & after.people:
        return True
    if first.place is not None and second.place is not None:
        return metres_between(first.place, second.place) <= MOMENT_RADIUS_METRES
    if first.taken_at is None or second.taken_at is None:
        return False
    return abs((second.taken_at - first.taken_at).total_seconds()) <= MOMENT_WINDOW_MINUTES * 60


def _lengths_hold(shots: Sequence[LayoutShot]) -> bool:
    videos = [shot.seconds for shot in shots if shot.moving]
    stills = [shot.seconds for shot in shots if not shot.moving]
    if videos and min(videos) < _VIDEO_LENGTH_SHARE * max(videos):
        return False
    return not (videos and stills and max(videos) > _VIDEO_OVER_STILL * min(stills))


def _faces_kept(shot: LayoutShot, cell: CellBox) -> bool:
    """Filling ``cell`` by cropping keeps every face of ``shot`` whole.

    A video is cropped about its centre, so its faces must sit inside that window. A
    still's crop moves to its faces, so they only have to fit in it together;
    otherwise the still would keep its whole picture with blurred bands in the cell.
    """
    if not shot.faces:
        return True
    shot_shape, cell_shape = shot.width / shot.height, cell.width / cell.height
    kept = min(shot_shape, cell_shape) / max(shot_shape, cell_shape)
    # A cell wider than the shot crops its top and bottom; a narrower one its sides.
    spans = [
        (top, bottom) if cell_shape > shot_shape else (left, right)
        for left, top, right, bottom in shot.faces
    ]
    if not shot.moving:
        padded = [
            (max(0.0, start - (end - start) * _FACE_AIR), min(1.0, end + (end - start) * _FACE_AIR))
            for start, end in spans
        ]
        return max(e for _, e in padded) - min(s for s, _ in padded) <= kept + 1e-6
    low, high = (1 - kept) / 2 - _FACE_SLACK, (1 + kept) / 2 + _FACE_SLACK
    return all(low <= start and end <= high for start, end in spans)


def may_share(shots: Sequence[LayoutShot], canvas: tuple[int, int]) -> bool:
    """Whether these shots, in the film's order, can share one slot on ``canvas``."""
    if not all(other_shape(shot, canvas) for shot in shots) or _repeats_inside(shots):
        return False
    cell = cell_boxes(canvas, len(shots))[0]
    if not all(_faces_kept(shot, cell) for shot in shots):
        return False
    if not all(starmap(_one_occasion, pairwise(shots))):
        return False
    return _lengths_hold(shots)


def pairable(shots: Sequence[LayoutShot], canvas: tuple[int, int]) -> frozenset[str]:
    """The shots that could share a slot, before anyone reads their faces.

    A slot holds neighbours of the canvas's other shape, of one occasion, never two takes
    of one picture; a shot with no such neighbour shares no slot whatever its faces, so its
    faces need not be read.
    """
    ids: set[str] = set()
    for before, after in pairwise(shots):
        if (
            other_shape(before, canvas)
            and other_shape(after, canvas)
            and not _repeats_inside((before, after))
            and _one_occasion(before, after)
        ):
            ids.update((before.asset_id, after.asset_id))
    return frozenset(ids)


def _repeats_inside(shots: Sequence[LayoutShot]) -> bool:
    ids = {shot.asset_id for shot in shots}
    return any(shot.repeats & (ids - {shot.asset_id}) for shot in shots)


def _spread(slots: Sequence[SharedSlot], count: int) -> list[SharedSlot]:
    """``count`` of ``slots``, evenly across them."""
    return [slots[int((index + 0.5) * len(slots) / count)] for index in range(count)]


def _within_share(slots: list[SharedSlot], shots: int) -> list[SharedSlot]:
    """The most of ``slots`` the film's pages allow, `SHARED_PAGE_SHARE` of them at most."""
    for count in range(len(slots), 0, -1):
        kept = _spread(slots, count)
        pages = shots - sum(len(slot.asset_ids) - 1 for slot in kept)
        if count <= pages * SHARED_PAGE_SHARE:
            return kept
    return []


def plan_shot_layout(shots: Sequence[LayoutShot], canvas: tuple[int, int], look: str) -> ShotLayout:
    """Group neighbouring shots into shared slots, three where they fit, else two, for at
    most `SHARED_PAGE_SHARE` of the film's pages."""
    if look == "fit":
        return ShotLayout(canvas)
    slots: list[SharedSlot] = []
    index = 0
    while index < len(shots):
        for size in (3, 2):
            group = shots[index : index + size]
            if len(group) == size and may_share(group, canvas):
                slots.append(
                    SharedSlot.of((shot.asset_id, shot.seconds, shot.moving) for shot in group)
                )
                index += size
                break
        else:
            index += 1
    return ShotLayout(canvas, tuple(_within_share(slots, len(shots))))
