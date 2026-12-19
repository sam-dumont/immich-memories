"""The cut's time on screen once its shared slots are counted (#2468).

A shared slot shows two or three shots for the longest one's time, plus its cells' way in
and out (`processing.slot_timing.slot_extensions`), so a cut with slots takes less of the
film than its shots' seconds add up to. Selection counts the cut
this way against its content budget: the time a slot frees goes to more of the film's
moments, through the same selection rules as any other shot. The slots are the ones the
render will make: the same planner (`processing.shot_layout.plan_shot_layout`) on the
film's own canvas and look, its cap on shared pages included, with the repeats the
duplicate review reads (`slot_repeats`). Faces are read only at the render; a slot they
refuse there leaves the film a little long, and the render trims its holds to fit.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

from immich_memories.analysis.selection.slot_repeats import SlotRepeats
from immich_memories.processing.join_policy import ShotFacts, parse_taken_at
from immich_memories.processing.shot_layout import (
    FilmScreen,
    LayoutShot,
    ShotLayout,
    plan_shot_layout,
)
from immich_memories.processing.slot_timing import slot_extensions

__all__ = ["ScreenTime"]

_MOVING_KINDS = frozenset({"video", "live-motion"})


def _seconds(row: Mapping[str, Any]) -> float:
    return float(row.get("seconds") or 0.0)


class ScreenTime:
    """Seconds a cut takes on screen: plain seconds, or with its shared slots counted once."""

    def __init__(
        self,
        screen: FilmScreen | None = None,
        assets: Mapping[str, Any] | None = None,
        repeats: SlotRepeats | None = None,
    ) -> None:
        self.screen = screen
        self._assets = assets or {}
        self._repeats = repeats or SlotRepeats(None, None)

    def layout(self, carriers: Sequence[Mapping[str, Any]]) -> ShotLayout | None:
        """The slots the render would make of this cut, or None with no film screen."""
        if self.screen is None:
            return None
        ordered = sorted(carriers, key=lambda row: str(row.get("taken", "")))
        alike: dict[str, set[str]] = {}
        for read in self._repeats.neighbours(ordered):
            if self._repeats.alike(read.first, read.second):
                alike.setdefault(read.first, set()).add(read.second)
                alike.setdefault(read.second, set()).add(read.first)
        shots = [self._shot(row, frozenset(alike.get(row["asset_id"], ()))) for row in ordered]
        return plan_shot_layout(shots, self.screen.canvas, self.screen.look)

    def _shot(self, row: Mapping[str, Any], repeats: frozenset[str]) -> LayoutShot:
        asset = self._assets.get(row["asset_id"])
        exif = getattr(asset, "exif_info", None)
        place = None
        if exif is not None and exif.latitude is not None and exif.longitude is not None:
            place = (float(exif.latitude), float(exif.longitude))
        people = frozenset(p.id for p in getattr(asset, "people", ()) if p.id)
        return LayoutShot(
            row["asset_id"],
            int(getattr(asset, "width", 0) or 0),
            int(getattr(asset, "height", 0) or 0),
            _seconds(row),
            row.get("kind") in _MOVING_KINDS,
            ShotFacts(taken_at=parse_taken_at(row.get("taken")), place=place),
            people,
            repeats=repeats,
        )

    def pages(self, carriers: Sequence[Mapping[str, Any]], page_seconds: float = 0.0) -> int:
        """How many pages the cut shows: a shot alone is one, and so is a shared slot.

        With ``page_seconds`` (a page's share of the budget), the slots' added motion
        counts too, rounded up to whole pages, so the pages still fit the time.
        """
        layout = self.layout(carriers)
        if self.screen is None or layout is None:
            return len(carriers)
        absorbed = sum(len(slot.asset_ids) - 1 for slot in layout.slots)
        motion = sum(slot_extensions(layout.slots, self.screen.join).values())
        added = math.ceil(motion / page_seconds) if page_seconds > 0 and motion > 0 else 0
        return len(carriers) - absorbed + added

    def seconds(self, carriers: Sequence[Mapping[str, Any]]) -> float:
        """The cut's seconds on screen: a shared slot counts its longest shot once."""
        layout = self.layout(carriers)
        if self.screen is None or layout is None or not layout.slots:
            return sum(_seconds(row) for row in carriers)
        return layout.screen_seconds(
            ((row["asset_id"], _seconds(row)) for row in carriers),
            slot_extensions(layout.slots, self.screen.join),
        )
