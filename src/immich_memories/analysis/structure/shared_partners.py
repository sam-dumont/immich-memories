"""A partner for the film's lone shots of the canvas's other shape (#2468).

A landscape shot alone on a portrait canvas is a narrow strip between two bands; two of
one occasion fill the screen together. Selection keeps about one picture per moment, so a
kept shot rarely has a neighbour to share with, however many pictures its occasion holds.

This runs once, on the finished film: its shots, their order, their holds, its length and
its own shared slots are settled, and nothing here changes one of them. It looks through
the period's other stills for one that can join a lone still on its screen:

* taken between the kept shots before and after it, so the film stays in capture order;
* the slot rules of any shared slot (`processing.shot_layout.may_share`): the canvas's
  other shape, one occasion, faces whole;
* no repeat of any shot of the film, by the duplicate review's own readings;
* the picture checks a shot of its own would pass, and the audience check.

The best one joins: starred first, then the better picture. With fewer shared slots left than
lone shots, those a starred still can join are served first, then the film's own order. A
partner takes its lead's hold and changes no other shot's; the time its screen needs to
be looked at comes on top of the film (`processing.slot_timing.slot_lengths`). The film's
shared slots stay within one screen in six.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from immich_memories.analysis.selection.screen_time import ScreenTime
from immich_memories.analysis.selection.slot_repeats import SlotRepeats
from immich_memories.processing.shot_layout import (
    SHARED_PAGE_SHARE,
    ShotLayout,
    may_share,
    other_shape,
)

__all__ = ["PARTNER_OF", "join_partners"]

# On a partner's row: the kept shot whose screen it shares.
PARTNER_OF = "partner_of"
_STILL = "still"

Rows = Sequence[Mapping[str, Any]]


def _taken(row: Mapping[str, Any]) -> str:
    return str(row.get("taken", ""))


class _Film:
    """The finished film, and whether a still can join a lone one on its screen."""

    def __init__(
        self,
        cut: list[dict[str, Any]],
        layout: ShotLayout,
        screen: ScreenTime,
        repeats: SlotRepeats,
    ) -> None:
        # The live cut: a partner that joined counts for the ones tried after it.
        self.cut = cut
        self._layout, self._screen, self._repeats = layout, screen, repeats

    def room(self) -> int:
        """How many more shared slots the film's pages allow; a partner adds no page."""
        slots = self._layout.slots
        pages = len(self.cut) - sum(len(slot.asset_ids) - 1 for slot in slots)
        return int(pages * SHARED_PAGE_SHARE) - len(slots)

    def _other_still(self, row: Mapping[str, Any]) -> bool:
        return row.get("kind") == _STILL and other_shape(
            self._screen.shot(row), self._layout.canvas
        )

    def leads(self) -> list[dict[str, Any]]:
        """The stills of the canvas's other shape alone on their screen."""
        return [
            row
            for row in self.cut
            if self._other_still(row) and self._layout.slot_of(row["asset_id"]) is None
        ]

    def left_out(self, pool: Rows) -> list[Mapping[str, Any]]:
        """The period's stills of that shape the film doesn't show."""
        shown = {a for row in self.cut for a in (row["asset_id"], *(row.get("members") or ()))}
        return [unit for unit in pool if unit["asset_id"] not in shown and self._other_still(unit)]

    def between(self, lead: Mapping[str, Any], unit: Mapping[str, Any]) -> bool:
        """Taken between the shots either side of the lead."""
        at = next(i for i, row in enumerate(self.cut) if row is lead)
        before = _taken(self.cut[at - 1]) if at else ""
        after = _taken(self.cut[at + 1]) if at + 1 < len(self.cut) else None
        return before <= _taken(unit) and (after is None or _taken(unit) <= after)

    def refuses(self, lead: Mapping[str, Any], unit: Mapping[str, Any]) -> str | None:
        """Why this still can't share the lead's screen, or None when it can."""
        pair = [self._screen.shot(lead), self._screen.shot({**unit, "seconds": lead["seconds"]})]
        if _taken(unit) < _taken(lead):
            pair.reverse()
        # Without faces first: they are read only for a still nothing else refuses.
        if not may_share(pair, self._layout.canvas):
            return "occasion"
        if any(self._repeats.alike(row["asset_id"], unit["asset_id"]) for row in self.cut):
            return "repeat"
        whole = [self._screen.with_faces(shot) for shot in pair]
        return None if may_share(whole, self._layout.canvas) else "faces"

    def place(self, lead: dict[str, Any], partner: dict[str, Any]) -> None:
        """``partner`` beside ``lead`` in capture order, with its lead's hold."""
        after = _taken(partner) >= _taken(lead)
        pair = (lead, partner) if after else (partner, lead)
        slot = [row["asset_id"] for row in pair]
        at = next(i for i, row in enumerate(self.cut) if row is lead)
        joined = {
            PARTNER_OF: lead["asset_id"],
            "seconds": lead["seconds"],
            "repeats": [],
            "slot": slot,
        }
        self.cut.insert(at + 1 if after else at, partner | joined)
        lead["slot"] = slot


def _partner_for(
    lead: Mapping[str, Any],
    film: _Film,
    stills: Rows,
    row_of: Callable[[str], dict | None],
    refuses: Callable[[Mapping[str, Any], Rows], Any],
    outcome: Counter[str],
) -> dict[str, Any] | None:
    """The first of ``stills`` that can join ``lead``; ``outcome`` counts why others can't."""
    for unit in stills:
        if not film.between(lead, unit):
            continue
        reason = film.refuses(lead, unit)
        row = row_of(unit["asset_id"]) if reason is None else None
        if row is not None:
            refusal = refuses(row, film.cut)
            if refusal is None:
                return row
            reason = refusal.rule
        outcome[reason or "no story"] += 1
    return None


def _turns(stills: Rows, *, short: bool) -> list[Rows]:
    """The stills offered to every lead, turn by turn: with too few seats for them all, the
    starred ones first, so a pair that brings a star is never left standing for one without."""
    starred = [unit for unit in stills if unit.get("favourite")]
    if not (short and starred):
        return [stills]
    return [starred, [unit for unit in stills if not unit.get("favourite")]]


def join_partners(
    cut: list[dict[str, Any]],
    *,
    pool: Rows,
    screen: ScreenTime,
    repeats: SlotRepeats,
    row_of: Callable[[str], dict | None],
    refuses: Callable[[Mapping[str, Any], Rows], Any],
    quality: Callable[[str], float],
) -> dict[str, Any]:
    """Add each partner to ``cut`` beside its lead; returns what was looked at, and why the
    rest stayed out."""
    layout = screen.layout(cut)
    if layout is None or screen.screen is None or screen.screen.look == "fit":
        return {"leads": 0, "joined": 0}
    film = _Film(cut, layout, screen, repeats)
    stills = sorted(
        film.left_out(pool),
        key=lambda unit: (not unit.get("favourite"), -quality(unit["asset_id"]), _taken(unit)),
    )
    room, leads = film.room(), film.leads()
    asked: dict[str, Counter[str]] = {}
    for offered in _turns(stills, short=room < len(leads)):
        for lead in leads:
            seated = sum(outcome["joined"] for outcome in asked.values())
            outcome = asked.get(lead["asset_id"], Counter())
            if seated >= room or outcome["joined"]:
                continue
            asked[lead["asset_id"]] = outcome
            if partner := _partner_for(lead, film, offered, row_of, refuses, outcome):
                film.place(lead, partner)
                outcome["joined"] += 1
    return {
        "room": room,
        "leads": len(leads),
        "stills": len(stills),
        "joined": sum(outcome["joined"] for outcome in asked.values()),
        "asked": [dict(outcome) for outcome in asked.values()],
    }
