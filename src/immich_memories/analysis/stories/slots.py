"""Words to slots: how a story's weight, and the partitions it falls in, become picture slots.

The only arithmetic of the story-first selection lives here. The synthesis weighs each story in
words; this module turns those words into a number of pictures, capped by the moments the story
actually holds, and — where a product limits how much any one calendar partition may carry —
reserves that physical capacity in the same order.
"""

from __future__ import annotations

import math
import operator
from collections.abc import Callable, Collection, Mapping, Sequence
from typing import Any

from immich_memories.analysis.stories.shortlist import DepictedChoice, spaced_choices

DEEPENING_WEIGHTS = ("dominant", "major", "minor")


def weight_caps(slots: int) -> dict[str, int]:
    """Words to slots. Dominant may take half, major a quarter, minor two, a glimpse one."""
    return {
        "dominant": max(1, math.ceil(slots / 2)),
        "major": max(1, math.ceil(slots / 4)),
        "minor": 2 if slots >= 8 else 1,
        "glimpse": 1,
        "none": 0,
    }


class _Grants:
    """The slots handed out so far, and what each story may still take."""

    def __init__(
        self,
        stories: Sequence[Mapping[str, Any]],
        slots: int,
        capacity: Mapping[str, int],
        already: Mapping[str, int],
        reserve_slot: Callable[[Mapping[str, Any]], bool] | None,
        era_of: Mapping[str, str] | None = None,
        era_share: int | None = None,
    ) -> None:
        self.stories = stories
        self.already = already
        self.capacity = capacity
        self.granted = {s["key"]: 0 for s in stories}
        self.remaining = slots
        self._reserve = reserve_slot
        self._era_of = era_of or {}
        self._era_share = era_share
        self._members: dict[str, list[str]] = {}
        present = {s["key"] for s in stories}
        for s in stories:
            if s.get("depth_to") in present:
                self._members.setdefault(s["depth_to"], []).append(s["key"])

    def held(self, s) -> int:
        """What a story holds so far; the depth holder of a recurring kind counts its whole kind."""
        keys = (
            self._members.get(s["key"], [s["key"]]) if s.get("depth_to") == s["key"] else [s["key"]]
        )
        return sum(self.granted.get(k, 0) + self.already.get(k, 0) for k in keys)

    def deepens(self, s) -> bool:
        """Every member of a recurring kind keeps one picture; only its depth holder takes more."""
        own = self.granted[s["key"]] + self.already.get(s["key"], 0)
        return own == 0 or s.get("depth_to") not in self._members or s.get("depth_to") == s["key"]

    def of_weight(self, weight: str) -> list[Mapping[str, Any]]:
        return [s for s in self.stories if s["weight"] == weight]

    def room(self, s) -> int:
        own = max(
            0,
            self.capacity.get(s["key"], 0) - self.granted[s["key"]] - self.already.get(s["key"], 0),
        )
        era = self._era_of.get(s["key"])
        if self._era_share is None or era is None:
            return own
        held = sum(
            self.granted[k["key"]] + self.already.get(k["key"], 0)
            for k in self.stories
            if self._era_of.get(k["key"]) == era
        )
        return min(own, max(0, self._era_share - held))

    def grant(self, s) -> None:
        self.granted[s["key"]] += 1
        self.remaining -= 1

    def take(self, s, cap: int) -> bool:
        """Dominant and major stories need presence before depth. The dominant allowance is
        up to half, not a reservation that can erase another must-show occasion."""
        own = self.granted[s["key"]] + self.already.get(s["key"], 0)
        if (
            self.remaining > 0
            and self.room(s) > 0
            and self.deepens(s)
            and (self.held(s) < cap or (own == 0 and cap > 0))
            and (self._reserve is None or self._reserve(s))
        ):
            self.grant(s)
            return True
        return False

    def reserved(self, s) -> bool:
        return self._reserve is None or self._reserve(s)

    def take_each(self, weight: str, cap: int) -> None:
        """Presence, in funding order. A trip takes the depth it reserved at its own turn."""
        for s in self.stories:
            if s["weight"] != weight:
                continue
            wanted = max(cap, s.get("reserve") or 0)
            while self.take(s, wanted):
                pass

    def take_one_per_era(self, era_of: Mapping[str, str], *, pool_is_subject: bool = False) -> None:
        """One picture per era, from the era's first story that can still take one. A story
        weighed "none" takes its era's voice only in a pool chosen for the film's subject, where
        every year that holds pictures gets a shot."""
        voiced = {
            era_of.get(s["key"])
            for s in self.stories
            if self.granted[s["key"]] + self.already.get(s["key"], 0)
        }
        for s in self.stories:
            era = era_of.get(s["key"])
            speaks = pool_is_subject or s["weight"] != "none"
            if era is not None and era not in voiced and speaks and self.take(s, 1):
                voiced.add(era)

    def take_one_per_day(self, weight: str, cap: int = 1) -> None:
        """Texture is a glance at a day, not a series; a day's second one waits its turn."""
        days: set[str] = set()
        for s in self.stories:
            if s["weight"] == weight and s.get("first_day", "") not in days and self.take(s, cap):
                days.add(s.get("first_day", ""))
                # an event takes the depth it reserved at its own turn, as a trip does
                while s.get("reserve") and self.take(s, s["reserve"]):
                    pass

    def fill(self, weight: str, cap: int) -> None:
        group = self.of_weight(weight)
        progressed = True
        while self.remaining > 0 and progressed:
            offered = [self.take(s, max(cap, s.get("reserve") or 0)) for s in group]
            progressed = any(offered)


def _minor_breadth(plan: _Grants, cap: int) -> None:
    """Breadth over minors goes by day: a day gets its second minor only after every other minor
    day has one, so six small occasions of one afternoon do not take six of the film's pictures."""
    minors = plan.of_weight("minor")
    progressed = True
    while plan.remaining > 0 and progressed:
        by_day: dict[str, int] = {}
        for s in minors:
            day = s.get("first_day", "")
            by_day[day] = (
                by_day.get(day, 0) + plan.granted[s["key"]] + plan.already.get(s["key"], 0)
            )
        ordered = sorted(
            minors, key=lambda s: (by_day.get(s.get("first_day", ""), 0), minors.index(s))
        )
        offered = [plan.take(s, cap) for s in ordered]
        progressed = any(offered)


def _deepen(plan: _Grants, caps: Mapping[str, int] | None = None) -> None:
    """Leftover slots deepen the weighed stories one moment at a time while they have moments.

    With `caps` (a person film) a story deepens only up to what its weight grants, or the depth
    a trip reserved: the slots a sparse life cannot fill stay empty and the film goes short,
    rather than all landing on the one small day that still had moments left.
    """
    deepen = [s for s in plan.stories if s["weight"] in DEEPENING_WEIGHTS]
    progressed = True
    while plan.remaining > 0 and progressed:
        progressed = False
        for s in deepen:
            if (
                plan.remaining > 0
                and plan.room(s) > 0
                and plan.reserved(s)
                and (caps is None or plan.held(s) < max(caps[s["weight"]], s.get("reserve") or 0))
            ):
                plan.grant(s)
                progressed = True


def allocate_slots(
    stories: Sequence[Mapping[str, Any]],
    slots: int,
    capacity: Mapping[str, int],
    already: Mapping[str, int] | None = None,
    *,
    reserve_slot: Callable[[Mapping[str, Any]], bool] | None = None,
    era_of: Mapping[str, str] | None = None,
    pool_is_subject: bool = False,
    era_share: int | None = None,
    capped_depth: bool = False,
) -> dict[str, int]:
    """Slots per story from its weight, capped by the moments it holds. Stories come in weight
    order. With `era_of` (a story's era, for the stories that lie inside one), every era first
    gets one picture, from its first story in that order, before any story takes a second. A dominant or major story with a `reserve` (a trip) takes that many where the others
    take their first picture. Leftover slots deepen dominant, then major, then minor stories one
    moment at a time while they have moments; a glimpse stays one picture and "none" is never
    funded, except as its era's voice in a pool chosen for the film's subject
    (`pool_is_subject`). Stories of one recurring kind name their depth holder in `depth_to`:
    every member keeps one picture, and only the holder deepens, counting the whole kind.
    With `era_share`, no era holds more than that many pictures however its stories weigh: a
    film about the dates gives each one its turn, not its busiest one the film. With
    `capped_depth` (a person film) the leftover deepening also stops at each weight's cap."""
    counted = dict(already or {})
    plan = _Grants(
        stories, slots, capacity, counted, reserve_slot, era_of=era_of, era_share=era_share
    )
    caps = weight_caps(slots + sum(counted.values()))
    if era_of:
        plan.take_one_per_era(era_of, pool_is_subject=pool_is_subject)
    plan.take_each("dominant", 1)
    plan.take_each("major", 1)
    plan.fill("dominant", caps["dominant"])
    # Minors: one per day first; a day's second minor waits until the majors have their depth, so
    # six small occasions of one afternoon do not each take a picture before the year's occasions.
    plan.take_one_per_day("minor")
    plan.fill("major", caps["major"])
    plan.take_each("minor", 1)
    _minor_breadth(plan, caps["minor"])
    plan.take_one_per_day("glimpse", caps["glimpse"])
    _deepen(plan, caps if capped_depth else None)
    return plan.granted


def allocate_partition_slots(
    stories: Sequence[Mapping[str, Any]],
    slots: int,
    choices: Mapping[str, Mapping[str | None, Sequence[DepictedChoice]]],
    *,
    limit: int,
    used: Mapping[str | None, int],
    already: Mapping[str, int] | None = None,
    capped_depth: bool = False,
    most: Mapping[str, int] | None = None,
) -> tuple[dict[str, int], dict[str, dict[str | None, int]]]:
    """Reserve physical partition capacity in the existing story priority order."""
    reserved: dict[str | None, int] = dict(used)
    grants: dict[str, dict[str | None, int]] = {s["key"]: {} for s in stories}

    def reserve(story):
        key = story["key"]
        for part, available in choices[key].items():
            if part is not None and reserved.get(part, 0) >= limit:
                continue
            if grants[key].get(part, 0) >= len(available):
                continue
            grants[key][part] = grants[key].get(part, 0) + 1
            reserved[part] = reserved.get(part, 0) + 1
            return True
        return False

    capacity = {
        key: sum(map(len, parts.values())) + (already or {}).get(key, 0)
        for key, parts in choices.items()
    }
    capacity |= {key: min(capacity[key], count) for key, count in (most or {}).items()}
    counts = allocate_slots(
        stories,
        slots,
        capacity,
        already=already,
        reserve_slot=reserve,
        capped_depth=capped_depth,
    )
    return counts, grants


class PartitionedSlots:
    """Which calendar partition a picture falls in, and how the film's slots divide across them.

    Without a product partition limit this is a pass-through: one nameless partition holding
    every choice, and the plain weight allocation.
    """

    def __init__(
        self,
        unit_by_asset: Mapping[str, Any],
        *,
        partition_of: Callable[[str], str | None] | None = None,
        limit: int | None = None,
        voiced: bool = False,
        every_era_speaks: bool = False,
        even_eras: bool = False,
        story_shares: bool = False,
    ) -> None:
        self._unit_by_asset = unit_by_asset
        # No story deepens past its share of the cut, or past what its weight grants (a person
        # film): read by the slot allocation and the depth fill.
        self.story_shares = story_shares
        self._partition_of = partition_of
        self.limit = limit
        self._voiced = voiced
        self._every_era_speaks = every_era_speaks
        self._even_eras = even_eras
        self._most_moments: dict[str, int] = {}

    def hold_to(self, most_moments: Mapping[str, int]) -> None:
        """Stories whose grant is settled below the moments they offer: every moment stays on
        offer, and no allocation gives the story more than this many of them."""
        self._most_moments = dict(most_moments)

    def most_moments(self, story_key: str) -> int | None:
        """How many moments a story held to its grant may show; None for every other story."""
        return self._most_moments.get(story_key)

    @property
    def every_era_speaks(self) -> bool:
        """Every partition speaks, whatever its stories weigh: the film is about the dates."""
        return self._voiced and self._every_era_speaks

    @property
    def even_eras(self) -> bool:
        """Every partition takes its turn, one picture at a time: the film is about the dates,
        so no one occurrence's busy afternoon takes the film (on this day, a holiday)."""
        return self._voiced and self._even_eras

    @property
    def voice_of(self) -> Callable[[str], str | None] | None:
        """The partition of a capture time, for a product that gives every one a voice."""
        return self._partition_of if self._voiced else None

    def eras(
        self, choices: Mapping[str, Sequence[DepictedChoice]], silent: Collection[str] = ()
    ) -> dict[str, str] | None:
        """The partition each story lies inside, for a product that gives every one a voice.

        A story spanning two partitions is left out: its one picture could land in either. So is
        a `silent` story, one whose every offered moment failed the standing gate: its
        partition's voice goes to the partition's next story.
        """
        if not self._voiced or self._partition_of is None:
            return None
        eras: dict[str, str] = {}
        for key, story_choices in choices.items():
            if key in silent:
                continue
            parts = {self._partition_of(c.taken) for c in story_choices}
            if len(parts) == 1 and (part := parts.pop()) is not None:
                eras[key] = part
        return eras

    def quiet(
        self,
        choices: Mapping[str, Sequence[DepictedChoice]],
        silent: Sequence[str],
        carriers: Sequence[Mapping[str, Any]],
        *,
        slots: int | None = None,
    ) -> list[dict[str, Any]]:
        """The partitions promised a voice that ended with no shot, and why.

        Either every story of theirs granted one fell silent (see `eras`), or the film ran out of
        shots first (`slots`, when every one was spent), or no picture of theirs could be placed.
        """
        if self.voice_of is None:
            return []
        eras = self.eras(choices) or {}
        voiced = {self.voice_of(str(c["taken"])) for c in carriers}
        quiet: dict[str, list[str]] = {}
        for key in silent:
            if (era := eras.get(key)) is not None and era not in voiced:
                quiet.setdefault(era, []).append(key)
        rows = [
            {
                "partition": era,
                "stories": keys,
                "reason": "no picture of these stories stands on its own",
            }
            for era, keys in sorted(quiet.items())
        ]
        full = slots is not None and len(carriers) >= slots
        unplaced = {era for era in eras.values() if era not in voiced and era not in quiet}
        rows.extend(
            {
                "partition": era,
                "stories": sorted(key for key, of in eras.items() if of == era),
                "reason": (
                    "the film has no shot left for it"
                    if full
                    else "none of its pictures could be placed"
                ),
            }
            for era in sorted(unplaced)
        )
        return sorted(rows, key=operator.itemgetter("partition"))

    def _era_share(
        self,
        eras: Mapping[str, str] | None,
        budget: int,
        already: Mapping[str, int] | None,
        carriers: Sequence[Mapping[str, Any]] = (),
    ) -> int | None:
        """The pictures one era may hold when every era takes its turn, or None."""
        if not self.even_eras or not eras:
            return None
        return self.era_share(budget + sum((already or {}).values()), carriers, eras.values())

    def era_share(
        self,
        slots: int,
        carriers: Sequence[Mapping[str, Any]],
        more_eras: Collection[str] = (),
    ) -> int:
        """An even split of `slots` over every era the cut shows or could show, rounded up.

        The eras already in the cut count too: a later pass offers only the stories with
        moments left, and splitting the film over those alone handed one year the film again.
        """
        voice_of = self._partition_of
        held = {voice_of(str(c["taken"])) for c in carriers} if voice_of else set()
        eras = {era for era in (*held, *more_eras) if era is not None}
        return max(1, math.ceil(slots / max(1, len(eras))))

    def of_asset(self, asset: str) -> str | None:
        if self.limit is None or self._partition_of is None:
            return None
        return self._partition_of(self._unit_by_asset[asset][1]["taken"])

    def split(self, choices: Sequence[DepictedChoice]) -> dict[str | None, list[DepictedChoice]]:
        """One choice per partition its members fall in, carried by that partition's own pictures."""
        if self.limit is None:
            return {None: list(choices)}
        parts: dict[str | None, list[DepictedChoice]] = {}
        for choice in choices:
            members: dict[str | None, list[str]] = {}
            for asset in choice.members:
                members.setdefault(self.of_asset(asset), []).append(asset)
            for part, assets in members.items():
                parts.setdefault(part, []).append(
                    DepictedChoice(
                        key=choice.key,
                        episode=choice.episode,
                        taken=self._unit_by_asset[assets[0]][1]["taken"],
                        content=choice.content,
                        primary=assets[0],
                        alternatives=assets[1:],
                    )
                )
        return parts

    def allocate(
        self,
        stories: Sequence[Mapping[str, Any]],
        choices: Mapping[str, Sequence[DepictedChoice]],
        budget: int,
        *,
        carriers: Sequence[Mapping[str, Any]] = (),
        already: Mapping[str, int] | None = None,
        silent: Collection[str] = (),
    ) -> tuple[dict[str, int], dict[str, dict[str | None, int]]]:
        # Nearby alternatives compete for the same physical slot, but remain in
        # the candidate pool until the pick. Counting them as depth would overfund it.
        capacity_choices = {
            key: spaced_choices(value, self._unit_by_asset, already=carriers)
            for key, value in choices.items()
        }
        if self.limit is None:
            eras = self.eras(capacity_choices, silent)
            counts = allocate_slots(
                stories,
                budget,
                {
                    k: min(len(v), self._most_moments.get(k, len(v)))
                    for k, v in capacity_choices.items()
                },
                already=already,
                era_of=eras,
                pool_is_subject=self._every_era_speaks,
                era_share=self._era_share(eras, budget, already, carriers),
                capped_depth=self.story_shares,
            )
            return counts, {key: {None: count} for key, count in counts.items()}
        used: dict[str | None, int] = {}
        for carrier in carriers:
            part = self.of_asset(carrier["asset_id"])
            used[part] = used.get(part, 0) + 1
        return allocate_partition_slots(
            stories,
            budget,
            {key: self.split(value) for key, value in capacity_choices.items()},
            limit=self.limit,
            used=used,
            already=already,
            capped_depth=self.story_shares,
            most=self._most_moments,
        )
