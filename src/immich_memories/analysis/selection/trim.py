"""The allocation in reverse: which carriers leave when the production budget is tighter.

The production title budget depends on what was selected (a divider per month shown), so the
story planner's slots can overshoot it; this trim fits the minimum content back inside it.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from immich_memories.analysis.clips.budget import hold_floor


def trim_to_timing_budget(
    carriers: list[dict],
    content_budget_of: Callable[[list[dict]], float],
    min_seconds: float,
    protected: frozenset[str] = frozenset(),
    vouched: Callable[[Mapping[str, Any]], bool] = lambda _carrier: True,
    era_of: Callable[[str], str | None] | None = None,
    floor_for_stills: float | None = None,
    screen_seconds: Callable[[list[dict]], float] | None = None,
) -> tuple[list[dict], list[dict]]:
    """Drop carriers until their minimum content fits the production content budget of what remains.

    The budget depends on the selection (a month divider per month shown), so it is re-resolved
    after every drop. Drop order: the least weighed story first, and inside a story its latest
    picture; a story's only picture goes only when no lighter story still has one. A protected
    carrier (one the owner required) is never a victim; when only those remain the trim stops.
    A favourite is never a victim while a picture nothing vouches for (`vouched`) remains: the
    owner's star outranks the allocation's order. In a film that gives every partition a voice
    (`era_of`), a partition's only shot goes after every other. A dropped carrier carries the
    reason it was cut, which the selection sheet prints. `floor_for_stills`, when given, is a
    still's minimum instead of `min_seconds`: a longer photo duration keeps fewer stills.
    `screen_seconds`, when given, counts the minimum holds as they show on screen, a shared
    slot's shots once (`analysis.selection.screen_time`).
    """

    kept = carriers.copy()
    dropped: list[dict] = []
    while kept:
        budget = content_budget_of(kept)
        if _minimum_content(kept, min_seconds, floor_for_stills, screen_seconds) <= budget + 1e-6:
            break
        counts: dict[str, int] = {}
        for c in kept:
            counts[c.get("story_episode") or ""] = counts.get(c.get("story_episode") or "", 0) + 1
        open_ = [c for c in kept if c["asset_id"] not in protected]
        if not open_:
            break
        shield = any(not vouched(c) for c in open_)
        voices = sole_era_shots(kept, era_of)
        ranked = [
            (
                (
                    c["asset_id"] in voices,
                    shield and bool(c.get("favourite")),
                    _drop_rank(c, counts),
                ),
                c,
            )
            for c in open_
        ]
        best = min(rank for rank, _c in ranked)
        if best[-1] >= 14 and len(kept) == 1:
            break  # the dominant story's only picture stays whatever the budget says
        victim = max(
            (c for rank, c in ranked if rank == best), key=lambda c: c.get("taken") or ""
        )  # latest first
        kept.remove(victim)
        dropped.append(
            victim
            | {
                "reason": f"Cut to fit the film's {budget:.1f} s of content",
                "review_stage": "timing-trim",
            }
        )
    return kept, dropped


def _minimum_content(
    carriers: list[dict],
    min_seconds: float,
    floor_for_stills: float | None,
    screen_seconds: Callable[[list[dict]], float] | None = None,
) -> float:
    from immich_memories.speech.cuts import minimum_duration

    shortest = [
        c
        | {
            "seconds": minimum_duration(
                c, min_seconds if floor_for_stills is None else hold_floor(c, floor_for_stills)
            )
        }
        for c in carriers
    ]
    if screen_seconds is not None:
        return screen_seconds(shortest)
    return sum(c["seconds"] for c in shortest)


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
