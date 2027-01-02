"""Depth inside a story's moments, once pass 1/2 are done but the film is still short.

Split out of `selection.carriers` (#2083): `CarrierAdmission` composes a `DepthFill`
and hands it everything it reads or mutates on the admitted cut, through the `DepthFillHost`
contract below, rather than this module reaching into `CarrierAdmission`'s own internals.

A film still short after every selection pass spends its free content seconds here, in the
story's funding order, round-robin across every funded story so one deep story cannot
swallow a round meant for its neighbours: first the depicted moments the inventory found and
no pick took, then further frames of the chosen moments. Each one is admitted only once it is
its own shot (`immich_memories.planning.distinct_shots`) and the look-alike check confirms it
shows something new; nothing unchecked, and no refused variant, ever fills a slot this way.
When distinct shots run out before the budget does, the film stops and says so in one line.

A person film never takes a second frame of a moment it already shows, and no story of it grows
past what its weight grants: a sparse life is a short film, not its one dense night shown again.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import datetime
from functools import lru_cache
from typing import Any, Protocol

from immich_memories.analysis.facts.standing_facts import disqualifies_as_lone_carrier
from immich_memories.analysis.lookahead import Lookahead
from immich_memories.analysis.selection.depth import depth_ladder, neighbours
from immich_memories.analysis.selection.lookalike import LookAlikeCheck
from immich_memories.analysis.selection.picture_admission import PictureAdmission
from immich_memories.analysis.selection.places import PlaceShares
from immich_memories.analysis.selection.screen_time import ScreenTime
from immich_memories.analysis.selection.standing import WEIGHED_STORY_WEIGHTS, StandingGate
from immich_memories.analysis.stories.shortlist import DepictedChoice
from immich_memories.analysis.stories.slots import PartitionedSlots, weight_caps
from immich_memories.planning.distinct_shots import PICTURES_PER_BEAT, is_new_shot, is_own_beat
from immich_memories.planning.event_shots import is_event_shot


@lru_cache(maxsize=65536)
def _instant(taken: str) -> datetime:
    return datetime.fromisoformat(taken)


def _seconds_apart(taken: str, others: Sequence[str]) -> float:
    when = _instant(taken)
    return min((abs((when - _instant(o)).total_seconds()) for o in others), default=0.0)


class DepthFillHost(Protocol):
    """Everything the depth fill reads or mutates on the `CarrierAdmission` it serves."""

    carriers: list[dict]
    slots: int
    parts: PartitionedSlots
    stories: Sequence[Mapping[str, Any]]
    chosen_by_story: dict[str, list[str]]
    places: PlaceShares
    choices_of: dict[str, list[DepictedChoice]]
    gate: StandingGate
    lookalike: LookAlikeCheck
    pictures: PictureAdmission
    _mechanical_picks: bool
    _unit_by_asset: Mapping[str, Any]
    _used_choice_keys: set[str]
    _content_budget_seconds: float | None
    _content_tolerance_seconds: float
    screen: ScreenTime
    # A picture's thumbhash, on a film about one event; None on every other film.
    event_look: Callable[[str], str | None] | None

    def pages(self) -> int: ...

    def free(self, asset: str) -> bool: ...
    def _line_of(self, asset: str) -> str: ...
    def _crowds_its_place(self, s, choice, index, asset) -> bool: ...
    def _carrier_row(self, unit, family, s, choice, index, asset) -> dict: ...
    def _admit(self, s, choice, carrier, alternatives: list[str]) -> None: ...


class DepthFill:
    """One pass of the depth fill over a `CarrierAdmission`'s stories, shared state and all."""

    def __init__(self, host: DepthFillHost) -> None:
        self._host = host

    def run(self) -> None:
        if not self._host.lookalike.available:
            return
        self._deepen_round_robin()

    # -- budget -------------------------------------------------------------------

    def budget_met(self) -> bool:
        """Whether the film has spent the content budget the depth fill works against."""
        return self._depth_budget_met()

    def _depth_budget_met(self) -> bool:
        """Whether the depth fill should stop: content seconds against the real budget when
        one was sized, else the pass-1/pass-2 slot count a caller with no seconds budget
        still relies on (#2083)."""
        host = self._host
        if host._content_budget_seconds is None:
            return host.pages() >= host.slots
        return (
            self._content_seconds()
            >= host._content_budget_seconds - host._content_tolerance_seconds
        )

    def _content_seconds(self) -> float:
        """The cut's seconds on screen: a shared slot's shots count once (#2468), so the
        time a slot frees goes to further distinct shots like any other free time."""
        return self._host.screen.seconds(self._host.carriers)

    # -- the round-robin walk ------------------------------------------------------

    def _deepen_round_robin(self) -> None:
        """A film still short after every selection pass spends what room is left on further
        distinct shots, one at a time, round-robin across every story in funding order
        (#2083): draining one story's moments before its neighbours ever had a turn is how a
        person film kept filling the same handful of moments past the point of new material."""
        while not self._depth_budget_met() and self._one_round():
            pass

    def _one_round(self) -> bool:
        """One frame per story in funding order; whether any story took one.

        A film about the dates deepens one occurrence at a time: a round gives each era one
        frame, so a year of many stories does not take a turn per story.
        """
        progressed = False
        deepened: set[str] = set()
        for index, s in enumerate(self._host.stories, 1):
            if self._depth_budget_met():
                break
            era = self._era_of_story(s)
            if era is not None and (era in deepened or self._era_full(era)):
                continue
            if self._story_full(s):
                continue
            if self._deepen_once(index, s):
                progressed = True
                deepened.update([era] if era is not None else [])
        return progressed

    def _era_full(self, era: str) -> bool:
        """Whether an era already holds its even share of the film: the film goes short
        rather than handing one occurrence the turns the others had no picture for."""
        host = self._host
        voice_of = host.parts.voice_of
        assert voice_of is not None
        held = sum(voice_of(c["taken"]) == era for c in host.carriers)
        return held >= host.parts.era_share(host.slots, host.carriers)

    def _story_full(self, s) -> bool:
        """Whether a person film's story already holds its share of the cut: a quarter, half
        for a dominant one, and never more than its weight grants (two for a minor day, one
        for a glimpse). The film goes short rather than give one day of a person's life the
        turns the others had no picture for, as an era does in a film about the dates."""
        host = self._host
        if not host.parts.story_shares:
            return False
        held = sum(c["story_episode"] == s["key"] for c in host.carriers)
        share = 2 if s["weight"] == "dominant" else 4
        granted = max(weight_caps(host.slots).get(s["weight"], 0), s.get("reserve") or 0)
        return held >= min(granted, math.ceil((len(host.carriers) + 1) / share))

    def _era_of_story(self, s) -> str | None:
        """The era a story's frames lie in, on a film whose eras each take their turn."""
        host = self._host
        voice_of = host.parts.voice_of
        if not host.parts.even_eras or voice_of is None:
            return None
        eras = {voice_of(c["taken"]) for c in host.carriers if c["story_episode"] == s["key"]}
        return eras.pop() if len(eras) == 1 else None

    def _moments_within_grant(self, s) -> list[DepictedChoice]:
        """Every moment of the story, or only the ones it shows once a story held to its grant
        (`PartitionedSlots.hold_to`) has shown that many: what is left is further frames."""
        choices = self._host.choices_of[s["key"]]
        most = self._host.parts.most_moments(s["key"])
        chosen = set(self._host.chosen_by_story[s["key"]])
        if most is None or len(chosen) < most:
            return choices
        return [c for c in choices if c.key in chosen]

    def _offerable(self, s) -> list[DepictedChoice]:
        """This story's moments, holding only the pictures that could carry a frame.

        The model ranks a moment's members, so its ladder walks the top three by position.
        Ranked by capture facts alone, position says little, and a picture that cannot carry
        a frame at all must not spend one of the moment's three rungs: an eight-picture
        moment was shipping two frames with five usable ones left behind. The spares that
        remain keep favourites first, then spread in capture time from the frames of the
        moment already in the cut.
        """
        host = self._host
        choices = self._moments_within_grant(s)
        if not host._mechanical_picks:
            return choices
        host.gate.ensure([a for c in choices for a in c.members if host.free(a)])
        carried = {row["asset_id"] for row in host.carriers}
        offerable = []
        for c in choices:
            good = [a for a in c.members if a in carried or self._can_be_a_shot(a, s)]
            if not good:
                continue
            kept = [row["taken"] for row in host.carriers if row["depicted_moment"] == c.key]
            spare = sorted(
                (a for a in good if a not in carried),
                key=lambda a: (
                    not host._unit_by_asset[a][1].get("favourite"),
                    host._unit_by_asset[a][1].get("kind") not in ("video", "live-motion"),
                    -_seconds_apart(host._unit_by_asset[a][1]["taken"], kept),
                ),
            )
            members = [*(a for a in good if a in carried), *spare]
            offerable.append(replace(c, primary=members[0], alternatives=members[1:]))
        return offerable

    def _can_be_a_shot(self, asset: str, s) -> bool:
        """A dark or blurred picture is no more a moment's second shot than its first, unless it
        is starred."""
        host = self._host
        if not (host.free(asset) and host.gate.stands(asset, s["weight"], s["key"])):
            return False
        starred = host._unit_by_asset[asset][1].get("favourite")
        return bool(starred) or not disqualifies_as_lone_carrier(host._line_of(asset))

    def _deepens(self, s) -> bool:
        """A story the cut already shows deepens when it is weighed, or when every era of the
        film speaks whatever its stories weigh (on this day, #2134)."""
        host = self._host
        weighed = (
            s["weight"] in WEIGHED_STORY_WEIGHTS
            or host.parts.every_era_speaks
            or self._is_a_big_event(s)
        )
        return weighed and bool(host.chosen_by_story[s["key"]])

    def _is_a_big_event(self, s) -> bool:
        """A story holding a capture group of two beats' worth of pictures or more: a day's event
        is several shots even when the story reads as a glimpse beside the rest (#2211)."""
        return s["weight"] != "none" and any(
            len(c.members) >= 2 * PICTURES_PER_BEAT for c in self._host.choices_of[s["key"]]
        )

    def _deepen_once(self, index: int, s) -> bool:
        host = self._host
        if self._depth_budget_met() or not self._deepens(s):
            return False
        held = sum(c["story_episode"] == s["key"] for c in host.carriers)
        host.places.widen(s["key"], held + host.slots - len(host.carriers))
        ladder = list(
            depth_ladder(
                self._offerable(s),
                chosen=host.chosen_by_story[s["key"]],
                used=host._used_choice_keys,
                group_of=lambda asset: host._unit_by_asset[asset][1].get("moment"),
                kept=[c["asset_id"] for c in host.carriers if c["story_episode"] == s["key"]],
            )
        )
        host.gate.ensure([asset for _choice, asset in ladder if host.free(asset)])
        ahead, position_of = self._lookahead(ladder, s, index)
        for choice, asset in ladder:
            if self._depth_budget_met():
                break
            if not self._can_be_a_shot(asset, s):
                continue
            ahead.reach(position_of[asset])
            # A place-refused depth frame joins the same readmission ledger a place-refused
            # pass-1/2 carrier does (#2083), instead of a bare drop that `readmit` never saw.
            if host._crowds_its_place(s, choice, index, asset):
                continue
            family, unit = host._unit_by_asset[asset]
            row = host._carrier_row(unit, family, s, choice, index, asset)
            if not self._is_distinct_shot(s, row, choice):
                continue
            row = row | {"depth": True}
            if host.pictures.admits(row, cut=host.carriers, tier_of={}):
                continue
            host._used_choice_keys.add(choice.key)
            host._admit(s, choice, row, [])
            # One frame at a time: the next is spread from the frames kept, this one included.
            return True
        return self._back_from_its_place(s)

    def _back_from_its_place(self, s) -> bool:
        """Once the ladder has nothing left, bring back one of this story's pictures the place
        bound held out, now that the bound is widened for the film's free slots (#2772).

        A moment whose carrier waits for its place is marked used but never chosen, so the
        ladder offers it neither as an unchosen moment nor as rungs of a chosen one: the event's
        biggest moment stayed out of the depth fill and a rich day shipped four shots. Back in
        the cut, it is chosen, and its further frames are the next round's rungs. Asked only
        when the ladder is spent, so a picture that would come back after the fill anyway does
        not take a place's seat a depth frame of that place could have had.
        """
        host = self._host
        for row in host.lookalike.waiting_for_their_place(lambda _asset: True):
            if row["story"] != s["key"] or host.places.full(s["key"], row["crowds"]):
                continue
            if host.lookalike.readmit_one(row):
                return True
        return False

    def _lookahead(self, ladder, s, index) -> tuple[Lookahead, dict[str, int]]:
        """The ladder is walked until one frame is admitted: prepare it a doubling window ahead."""
        host = self._host
        rows: dict[str, dict] = {}

        def row_of(rung):
            choice, asset = rung
            if asset not in rows:
                family, unit = host._unit_by_asset[asset]
                rows[asset] = host._carrier_row(unit, family, s, choice, index, asset)
            return rows[asset]

        free_rungs = [rung for rung in ladder if host.free(rung[1])]
        position_of = {asset: position for position, (_choice, asset) in enumerate(free_rungs)}
        return Lookahead(free_rungs, host.pictures.prepare, row_of), position_of

    def _moment_sequence(self, s, choice: Any) -> list[str]:
        """Every picture of the moment, in capture order, whatever the offer has narrowed to."""
        host = self._host
        whole = next((c for c in host.choices_of[s["key"]] if c.key == choice.key), choice)
        return sorted(whole.members, key=lambda a: host._unit_by_asset[a][1]["taken"])

    def _is_event_shot(self, row: dict) -> bool:
        """On a film about one event, the rule its length was counted by (`planning.event_shots`):
        a frame minutes from a kept one is its own shot when it looks different."""
        look = self._host.event_look
        return look is not None and is_event_shot(
            _instant(row["taken"]),
            look(row["asset_id"]),
            [(_instant(c["taken"]), look(c["asset_id"])) for c in self._host.carriers],
        )

    def _is_own_picture(self, row: dict) -> bool:
        """A starred picture of an event is its own shot unless the film already shows it."""
        own = row.get("own_picture")
        return own is not None and all(c.get("own_picture") != own for c in self._host.carriers)

    def _is_distinct_shot(self, s, row: dict, choice: Any) -> bool:
        """Depth only ever adds a frame that is its own shot (#2083): the shared distinct-shot
        rule against every kept frame of the same capture group, and that the final review's
        own look-alike question still calls new against the story it would join."""
        host = self._host
        kept_in_moment = [c for c in host.carriers if c.get("moment") == row.get("moment")]
        # A person film is the person across their life: a moment it shows has its one shot,
        # however far apart its frames were taken (#2083 asked it to stop, not deepen repeats).
        if host.parts.story_shares and kept_in_moment:
            return False
        if not (
            is_new_shot(row, kept_in_moment)
            or is_own_beat(row, kept_in_moment, self._moment_sequence(s, choice))
            or self._is_event_shot(row)
            or self._is_own_picture(row)
        ):
            return False
        # The look-alike question stays story-scoped, as it always was: an unchecked
        # (unhashed) neighbour anywhere in the story must still hold a brand-new moment
        # back, the same conservatism that keeps a thumbnail-less run from filling blind.
        kept_in_story = [c for c in host.carriers if c["story_episode"] == s["key"]]
        return host.lookalike.shows_something_new(
            s["key"], row, neighbours(row, kept_in_story), film=host.carriers
        )
