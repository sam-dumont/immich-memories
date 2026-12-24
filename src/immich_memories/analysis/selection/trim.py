"""The allocation in reverse: which carriers leave when the production budget is tighter.

The production title budget depends on what was selected (a divider per month shown), so the
story planner's slots can overshoot it; this trim fits the minimum content back inside it.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any

from immich_memories.analysis.clips.budget import hold_floor
from immich_memories.analysis.selection.story_time import StoryTime, story_of

_MOVING_KINDS = frozenset({"video", "live-motion"})
# Whose turn it is to give a shot, first to last (`trim_to_timing_budget`).
_OVER_ITS_SHARE, _STARRED_OVER_ITS_SHARE, _BY_WEIGHT, _LAST = range(4)


def trim_to_timing_budget(
    carriers: list[dict],
    content_budget_of: Callable[[list[dict]], float],
    min_seconds: float,
    protected: frozenset[str] = frozenset(),
    vouched: Callable[[Mapping[str, Any]], bool] = lambda _carrier: True,
    era_of: Callable[[str], str | None] | None = None,
    floor_for_stills: float | None = None,
    screen_seconds: Callable[[list[dict]], float] | None = None,
    stories: StoryTime | None = None,
) -> tuple[list[dict], list[dict]]:
    """Drop carriers until their minimum content fits the production content budget of what remains.

    The budget depends on the selection (a month divider per month shown), so it is re-resolved
    after every drop. Who gives, in order (`stories`, else this cut's own shots, say what each
    story's share of the time is):

    * an unstarred shot of a story above its share that has another, the furthest above first;
    * a starred one, while the story stays above its share without it;
    * then by weight: the least weighed story first; a story's only picture goes only when no
      lighter story still has one. Stories level with their share are all decided here;
    * last, a starred shot of a story below its share.

    Of the shots a story may give, they leave evenly along its span: a day keeps its only shot
    while another day has several, an unstarred shot goes before a starred one, then the fullest
    day gives, and in it the shot with the closest neighbours (`_Span`).

    A protected carrier (one the owner required) is never a victim; when only those remain the trim stops.
    A favourite is never a victim while a picture nothing vouches for (`vouched`) remains: the
    owner's star outranks the allocation's order. In a film that gives every partition a voice
    (`era_of`), a partition's only shot goes after every other. A dropped carrier carries the
    reason it was cut, which the selection sheet prints. `floor_for_stills`, when given, is a
    still's minimum instead of `min_seconds`: a longer photo duration keeps fewer stills.
    `screen_seconds`, when given, counts the minimum holds as they show on screen, a shared
    slot's shots once (`analysis.selection.screen_time`).
    """

    kept = carriers.copy()
    stories = stories or StoryTime.of(carriers)
    dropped: list[dict] = []
    while kept:
        budget = content_budget_of(kept)
        shortest = shortest_holds(kept, min_seconds, floor_for_stills)
        if (screen_seconds or _sum_of_holds)(shortest) <= budget + 1e-6:
            break
        victim = _victim(kept, shortest, protected, vouched, era_of, stories)
        if victim is None:
            break
        kept.remove(victim)
        dropped.append(
            victim
            | {
                "reason": f"Cut to fit the film's {budget:.1f} s of content",
                "review_stage": "timing-trim",
            }
        )
    return kept, dropped


def _victim(
    kept: list[dict],
    shortest: list[dict],
    protected: frozenset[str],
    vouched: Callable[[Mapping[str, Any]], bool],
    era_of: Callable[[str], str | None] | None,
    stories: StoryTime,
) -> dict | None:
    """The next shot to leave, in the order `trim_to_timing_budget` states, or None."""
    open_ = [c for c in kept if c["asset_id"] not in protected]
    if not open_:
        return None
    counts = Counter(map(story_of, kept))
    excess = stories.excess(shortest)
    held = {c["asset_id"]: c["seconds"] for c in shortest}

    def turn(c: Mapping[str, Any]) -> int:
        story = story_of(c)
        return _turn(c, held[c["asset_id"]], excess[story], another=counts[story] > 1)

    shield = any(not vouched(c) for c in open_)
    voices = sole_era_shots(kept, era_of)
    ranked = [
        (
            (
                c["asset_id"] in voices,
                shield and bool(c.get("favourite")),
                turn(c),
                -excess[story_of(c)] if turn(c) < _BY_WEIGHT else 0.0,
                _drop_rank(c, counts),
            ),
            c,
        )
        for c in open_
    ]
    best = min(rank for rank, _c in ranked)
    if best[-1] >= 14 and len(kept) == 1:
        return None  # the dominant story's only picture stays whatever the budget says
    tied = [c for rank, c in ranked if rank == best]
    span = _Span(kept)
    if best[2] < _BY_WEIGHT:
        return _over_its_share(tied, kept, held, span)
    # Between stories level with each other, the one that ends last gives, as it always has.
    giving = story_of(max(tied, key=lambda c: c.get("taken") or ""))
    victim = min((c for c in tied if story_of(c) == giving), key=span.turn)
    stories.give_up_a_shot(story_of(victim))
    return victim


def _turn(c: Mapping[str, Any], seconds: float, over: float, *, another: bool) -> int:
    """When a shot's turn comes, from how far its story is above its share of the time."""
    starred = bool(c.get("favourite"))
    if starred and over < 0:
        return _LAST
    if not another or over <= 0:
        return _BY_WEIGHT
    if not starred:
        return _OVER_ITS_SHARE
    return _STARRED_OVER_ITS_SHARE if over >= seconds else _BY_WEIGHT


def _sum_of_holds(carriers: list[dict]) -> float:
    return sum(c["seconds"] for c in carriers)


class _Span:
    """Where the kept shots lie in time, and which of them leaves the smallest hole."""

    def __init__(self, kept: Sequence[Mapping[str, Any]]) -> None:
        times = sorted(_when(c) for c in kept)
        self._shots_on = Counter(when.date() for when in times)
        # From the shot before to the one after: what the film would skip without this one.
        # Nothing lies past its first and last shots, so those open the widest hole.
        self._hole = {
            when: after - before
            for before, when, after in zip(times, times[1:], times[2:], strict=False)
        }

    def empties_its_day(self, c: Mapping[str, Any]) -> bool:
        return self._shots_on[_when(c).date()] == 1

    def turn(self, c: Mapping[str, Any]) -> tuple:
        """Sorts the shot to leave first; between equals, the latest."""
        when = _when(c)
        return (
            self.empties_its_day(c),
            bool(c.get("favourite")),
            -self._shots_on[when.date()],
            self._hole.get(when, timedelta.max),
            datetime.max - when,
        )


def _when(c: Mapping[str, Any]) -> datetime:
    taken = c.get("taken")
    return datetime.fromisoformat(str(taken)).replace(tzinfo=None) if taken else datetime.min


def _over_its_share(
    tied: list[dict], kept: list[dict], held: Mapping[str, float], span: _Span
) -> dict:
    """The shot a story above its share gives up: never its only moving one while a still can
    go, nor a day's only one while another day has several, and the longest, so the fewest leave."""
    story = story_of(tied[0])
    moving = [c for c in kept if story_of(c) == story and c.get("kind") in _MOVING_KINDS]
    return min(
        tied,
        key=lambda c: (
            len(moving) == 1 and c is moving[0],
            span.empties_its_day(c),
            -held[c["asset_id"]],
            span.turn(c),
        ),
    )


def shortest_holds(
    carriers: Sequence[Mapping[str, Any]], min_seconds: float, floor_for_stills: float | None = None
) -> list[dict]:
    """Every carrier at the shortest hold the fit may give it, a sentence kept whole."""
    from immich_memories.speech.cuts import minimum_duration

    return [
        dict(c)
        | {
            "seconds": minimum_duration(
                dict(c),
                min_seconds if floor_for_stills is None else hold_floor(c, floor_for_stills),
            )
        }
        for c in carriers
    ]


_DROP_ORDER = {"none": 0, "glimpse": 1, "minor": 2, "major": 3, "dominant": 4}


def _drop_rank(c: Mapping[str, Any], counts: Mapping[str, int]) -> int:
    """The allocation in reverse: glimpses first, then extra pictures lightest story first,
    then only pictures lightest story first; the dominant story's only picture last of all."""
    weight = _DROP_ORDER.get(str(c.get("story_weight")), 0)
    if weight <= 1:
        return 0
    return weight if counts[c.get("story_episode") or ""] > 1 else 10 + weight


def sole_era_shots(
    cut: Sequence[Mapping[str, Any]], era_of: Callable[[str], str | None] | None
) -> dict[str, str]:
    """The shots that are the only one in the cut of their partition (a year of a lifetime film).

    A film that promises every partition a voice (`voice_per_partition`) got that voice from the
    draft; a vote alone never takes it away, the same way it never takes a close family member's
    only shot. `era_of` maps a capture time to its partition, None for a film with no such promise.
    """
    if era_of is None:
        return {}
    shots_of: dict[str, list[str]] = {}
    for shot in cut:
        if (era := era_of(str(shot["taken"]))) is not None:
            shots_of.setdefault(era, []).append(shot["asset_id"])
    return {assets[0]: era for era, assets in shots_of.items() if len(assets) == 1}
