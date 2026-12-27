"""When a shared slot's cells move, how they move, and how long the slot lasts for it (#2468).

A slot's budget is the seconds selection gave it: its longest shot's. Its cells come in
and go out around that budget, not inside it:

* the entrance starts slowly under the incoming join, covering only part of the way
  while the join plays, speeds up once the join is over and lands eased over the clean
  wash; the exit is the same reversed: it leaves eased, is fastest before the outgoing
  join and slows to its end inside it. Two slots back to back both move slowly through
  the join between them;
* between the two the cells hold, in place and still, for the budget less at most
  `MOTION_ALLOWANCE` at each end that moves: half a second in all;
* the slot is made longer by whatever of its motion and joins the budget doesn't cover
  (`SlotTiming.around`), and selection counts that length (`slot_extensions`), so the
  film still meets its length;
* there are two or three pictures to look at, so the cells hold for at least the longest
  photo's own time plus a quarter of each other photo's (`looking_seconds`). A slot too short for that is made longer (`slot_lengths`), on
  top of the film's length: no other shot gives up time for it. A video adds nothing to
  it, as holding a slot past its videos would freeze them;
* the beat pass may make a slot of photos longer or shorter, and never leaves its cells in
  place for less than the longest photo's own time (`beat_cuts`).

Every cell of a slot moves on the same frames, with the same curve, computed for each
frame. Each slot comes in one of `ENTRANCES`, picked per slot from the cut itself
(`slot_entrances`): the same cut always gets the same ones, and two slots in a row never
share one.

In a film with effects the joins do all of this: its cells are `there` from the slot's first
frame to its last, and only its length still counts the ways in and out.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from immich_memories.processing.join_policy import LONG_FADE, overlap_seconds

if TYPE_CHECKING:
    from immich_memories.processing.shot_layout import SharedSlot

__all__ = [
    "ENTRANCES",
    "MOTION_ALLOWANCE",
    "SlotTiming",
    "longest_slots",
    "looking_seconds",
    "slot_entrances",
    "slot_extensions",
    "slot_lengths",
]

ENTRANCES = ("none", "slide", "drift", "parallax")
# Tests and measurements pin one entrance; None picks one per slot.
SLOT_ENTRANCE: str | None = None
# Seconds of the fast part of the way in, after the join, by entrance (a fade needs less).
_FAST = {"none": 0.35, "slide": 0.6, "drift": 0.6, "parallax": 0.6}
# The slow part spans the end of the join: at least this long, at most that long.
_SLOW_LEAST, _SLOW_MOST = 0.3, 0.5
# The slow part eases in (power 4), the fast part eases out to a stop (power 2); the share
# of the way covered slowly is set so the speed carries on smoothly from one to the other.
_EASE_IN, _EASE_OUT = 4, 2
# Of the motion and the join at each end, the most the slot's budget gives up.
MOTION_ALLOWANCE = 0.25
# The share of its own time each photo beside the longest one adds to a slot.
_EACH_OTHER_PHOTO = 0.25


@dataclass(frozen=True)
class _Way:
    """One end's motion: its slow part, ending ``turn`` seconds from that end, then its
    fast part."""

    slow: float
    fast: float
    turn: float

    @property
    def share(self) -> float:
        """The share of the way covered slowly: the speed at the turn is the same on both sides."""
        return _EASE_OUT * self.slow / (_EASE_IN * self.fast + _EASE_OUT * self.slow)

    @property
    def length(self) -> float:
        """Seconds from that end to where the cells are in place."""
        return self.turn + self.fast

    def progress(self, t: float) -> float:
        """How far in the cells are ``t`` seconds from that end, 0 to 1."""
        if self.fast <= 0:
            return 1.0
        start = self.turn - self.slow
        if t <= start:
            return 0.0
        if t < self.turn:
            return self.share * ((t - start) / self.slow) ** _EASE_IN
        if t < self.length:
            v = (t - self.turn) / self.fast
            return self.share + (1 - self.share) * (1 - (1 - v) ** _EASE_OUT)
        return 1.0


def _way(join: float, entrance: str, moves: bool) -> _Way:
    if not moves:
        return _Way(0.0, 0.0, join)
    slow = min(_SLOW_MOST, max(_SLOW_LEAST, join))
    return _Way(slow, _FAST[entrance], max(join, slow))


@dataclass(frozen=True)
class SlotTiming:
    """How long the slot lasts, the joins that overlap either end, and its entrance."""

    seconds: float
    opening: float = 0.0
    closing: float = 0.0
    entrance: str = "none"
    there: bool = False

    @classmethod
    def around(
        cls,
        budget: float,
        opening: float = 0.0,
        closing: float = 0.0,
        entrance: str = "none",
        *,
        settled: float = 0.0,
    ) -> SlotTiming:
        """The slot made for ``budget`` seconds of cells in place, its motion added, and at
        least ``settled`` seconds with every cell in place and still."""
        timing = cls(budget, opening, closing, entrance)
        start, end = timing.regions
        extra = max(0.0, start - MOTION_ALLOWANCE) + max(0.0, end - MOTION_ALLOWANCE)
        least = start + settled + end if settled > 0 else 0.0
        return replace(timing, seconds=max(budget + extra, least))

    @classmethod
    def of(
        cls, slot: SharedSlot, opening: float = 0.0, closing: float = 0.0, entrance: str = "none"
    ) -> SlotTiming:
        """``slot`` between joins that overlap it by ``opening`` and ``closing`` seconds."""
        return cls.around(slot.seconds, opening, closing, entrance, settled=slot.looking)

    @property
    def way_in(self) -> _Way:
        """Cells that only fade are simply there in a slot that cuts in."""
        return _way(self.opening, self.entrance, self.entrance != "none" or self.opening > 0)

    @property
    def way_out(self) -> _Way:
        """The cells stay to the end of a slot that cuts out."""
        return _way(self.closing, self.entrance, self.closing > 0)

    @property
    def regions(self) -> tuple[float, float]:
        """Seconds at the start, and at the end, given to the joins and the motion."""
        return self.way_in.length, self.way_out.length

    @property
    def landed(self) -> tuple[float, float]:
        """From when to when every cell is in place and still."""
        start, end = self.regions
        return start, self.seconds - end

    @property
    def lead(self) -> float:
        """Seconds the slot runs before its budget starts: where a video cell starts playing."""
        return max(0.0, self.regions[0] - MOTION_ALLOWANCE)

    def progress(self, t: float) -> float:
        """How far in the cells are at ``t``: 0 out, 1 in place."""
        if self.there:
            return 1.0
        return min(self.way_in.progress(t), self.way_out.progress(self.seconds - t))


def _pick(seed: str, choices: Sequence[str]) -> str:
    digest = hashlib.sha256(seed.encode()).digest()
    return choices[int.from_bytes(digest[:8], "big") % len(choices)]


def slot_entrances(slots: Sequence[SharedSlot]) -> tuple[str, ...]:
    """Each slot's entrance, in film order: picked from the cut's own shots, so the same cut
    always gets the same ones, never the same for two slots in a row."""
    if SLOT_ENTRANCE is not None:
        return (SLOT_ENTRANCE,) * len(slots)
    cut = "|".join(",".join(slot.asset_ids) for slot in slots)
    picked: list[str] = []
    for number, slot in enumerate(slots):
        choices = [name for name in ENTRANCES if not picked or name != picked[-1]]
        picked.append(_pick(f"{cut}#{number}:{','.join(slot.asset_ids)}", choices))
    return tuple(picked)


def looking_seconds(shots: Iterable[tuple[float, bool]]) -> float:
    """Seconds a slot of these (seconds, moving) shots holds in place at least: its longest
    photo's own time, plus a quarter of each other photo's; none when all it does is play."""
    holds = [seconds for seconds, moving in shots if not moving]
    if not holds:
        return 0.0
    longest = max(holds)
    return longest + _EACH_OTHER_PHOTO * (sum(holds) - longest)


def slot_lengths(slots: Sequence[SharedSlot], join: float) -> dict[SharedSlot, float]:
    """Seconds each slot takes in the film between two joins of ``join`` seconds."""
    return {
        slot: SlotTiming.of(slot, join, join, entrance).seconds
        for slot, entrance in zip(slots, slot_entrances(slots), strict=True)
    }


def longest_slots(slots: Sequence[SharedSlot], fade: float | None) -> dict[SharedSlot, float]:
    """Seconds each slot can take at most: between two of the longest joins a film has.

    What is made or allowed before the film's joins are known goes by this, so a photo's
    move never stops while its slot is still on screen.
    """
    return slot_lengths(slots, overlap_seconds(LONG_FADE, 0.5 if fade is None else fade))


def slot_extensions(slots: Sequence[SharedSlot], join: float) -> dict[SharedSlot, float]:
    """Seconds each slot's motion adds to its budget between two joins of ``join`` seconds:
    what selection counts for it."""
    return {
        slot: SlotTiming.around(0.0, join, join, entrance).seconds
        for slot, entrance in zip(slots, slot_entrances(slots), strict=True)
    }
