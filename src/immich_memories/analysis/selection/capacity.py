"""A story's capacity: the moments its capture groups offer, and what it can show distinctly.

The capture-group pass sets a story's raw capacity before a single carrier is picked. Two of
those groups can still be the same scene shot twice; `distinct_choices` folds a further one
into the one it repeats, by the final duplicate review's own hash and scene rule, so a story's
real capacity is never inflated past what it can show without the review taking it back.

The fold only ever reduces the folded story's own grant. The slack it frees is handed, one
moment at a time and in the planner's own funding order, to a weighed story that still has
unused raw capacity — never to a story already granted its whole raw capacity, whatever its
weight tier did to reach that. `parts.allocate` is never re-run against a mix of folded and
unfolded capacities: doing that let one story's fold change a neighbour's grant through the
water-filling the weight tiers already settled, which is the one thing `capacity_choices`
must never do.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import replace
from typing import Any

from immich_memories.analysis.selection.lookalike import PairLooksAlike
from immich_memories.analysis.selection.repeat_exemptions import repeat_may_be_refused
from immich_memories.analysis.selection.standing import WEIGHED_STORY_WEIGHTS
from immich_memories.analysis.stories.shortlist import (
    DepictedChoice,
    capture_group_moments,
)
from immich_memories.analysis.stories.slots import PartitionedSlots


def _capture_group_choices(
    stories: Sequence[Mapping[str, Any]],
    story_units: Mapping[str, list[dict]],
    **picking,
) -> dict[str, list[DepictedChoice]]:
    """Capture groups establish story capacity before its candidates are shortlisted."""
    choices_of: dict[str, list[DepictedChoice]] = {}
    for s in stories:
        out = capture_group_moments(story_units[s["key"]], **picking)
        for c in out:
            c.episode = s["key"]
        choices_of[s["key"]] = out
    return choices_of


def _seat_flagged_voices(
    stories: Sequence[Mapping[str, Any]],
    story_units: Mapping[str, list[dict]],
    offered: dict[str, list[DepictedChoice]],
    parts: PartitionedSlots,
    **picking,
) -> None:
    """A partition the film promised a voice, whose every moment was left unfunded for a pixel
    warning, offers its best flagged moment after all (#2210).

    A lone dark or blurry frame is better left out when something else can carry its moment, and
    a year with nothing else would otherwise be silent: one year of two is no on-this-day film.
    The standing gate still judges the frame afterwards, so a picture nothing can stand on stays out.
    """
    voice_of = parts.voice_of
    if voice_of is None:
        return
    voiced = {voice_of(c.taken) for choices in offered.values() for c in choices}
    unflagged: dict[str, Any] = picking | {"pixel_disqualified": lambda _asset: False}
    held_back: dict[str | None, list[tuple[str, DepictedChoice]]] = {}
    for s in stories:
        key = s["key"]
        known = {c.key for c in offered[key]}
        for c in capture_group_moments(story_units[key], **unflagged):
            if c.key not in known and (era := voice_of(c.taken)) not in voiced:
                held_back.setdefault(era, []).append((key, c))
    for era, rows in held_back.items():
        if era is None:
            continue
        key, choice = max(rows, key=lambda row: picking["quality"](row[1].primary))
        choice.episode = key
        offered[key] = sorted([*offered[key], choice], key=lambda c: c.taken)


def distinct_choices(
    choices: Sequence[DepictedChoice],
    unit_by_asset: Mapping[str, tuple[Any, dict]],
    story_key: str,
    hash_alike: PairLooksAlike | None,
    scene_alike: PairLooksAlike | None,
    close_family_of: Callable[[str], Collection[str]] = lambda _asset: (),
    *,
    limit: int | None = None,
) -> list[DepictedChoice]:
    """A story's capacity is the moments it can show distinctly, by the same hash and scene
    rule the final duplicate review applies over the finished cut (``hash_alike`` is
    `selection.final_hash_review.hash_repeat_relation`, the review's own `_Repeats._by_hash`,
    not a copy of it). A further capture group whose own primary frame already reads as a
    repeat of one kept folds into it, so its pictures stay reachable as depth, rather than
    claiming a slot the review would only take back once the cut is built.

    Every returned choice is a copy: the caller decides whether to use the fold at all, and
    the group it came from — ``choices`` itself, and the DepictedChoice objects in it — must
    stay exactly as offered either way.

    The final review's own exemptions hold here too (`repeat_may_be_refused`): a starred frame
    is never folded into a plain one it would repeat, since the favourite wins its moment, and
    neither is a group showing a close family member no kept group shows (#2071). Two starred
    frames close enough to be the owner's one "twin" moment are the final duplicate review's own
    call to make, over the finished cut, not a capacity question asked before a single
    carrier is picked.

    ``limit`` stops the fold once that many moments are kept: a story is granted no more than
    its grant, and the callers only read the count below it, which a longer list cannot change.
    """
    if hash_alike is None is scene_alike:
        return list(choices)
    carriers: dict[str, dict[str, Any]] = {}

    def as_carrier(asset_id: str) -> dict[str, Any]:
        if asset_id not in carriers:
            _family, unit = unit_by_asset[asset_id]
            carriers[asset_id] = {
                "asset_id": asset_id,
                "taken": unit["taken"],
                "kind": unit.get("kind"),
                "favourite": unit.get("favourite"),
                "story_episode": story_key,
            }
        return carriers[asset_id]

    def repeats(candidate: Mapping[str, Any], keeper: Mapping[str, Any], only_shot: bool) -> bool:
        return repeat_may_be_refused(
            candidate, keeper, only_shot=only_shot, twins_stay=True
        ) and bool(
            (hash_alike and hash_alike(candidate, keeper))
            or (scene_alike and scene_alike(candidate, keeper))
        )

    kept: list[DepictedChoice] = []
    shown: set[str] = set()
    for choice in choices:
        if limit is not None and len(kept) >= limit:
            break
        candidate = as_carrier(choice.primary)
        only_shot = bool(set(close_family_of(choice.primary)) - shown)
        match = next(
            (k for k in kept if repeats(candidate, as_carrier(k.primary), only_shot)), None
        )
        if match is None:
            kept.append(replace(choice))
            shown.update(close_family_of(choice.primary))
        else:
            match.alternatives = [
                *match.alternatives,
                *(a for a in choice.members if a not in match.members),
            ]
    return kept


def _spill_folded_slack(
    stories: Sequence[Mapping[str, Any]],
    pre_grant: Mapping[str, int],
    offered: Mapping[str, list[DepictedChoice]],
    distinct: Mapping[str, list[DepictedChoice]],
) -> tuple[dict[str, int], set[str]]:
    """Cap each over-granted story's own grant at its distinct count, and hand the total
    slack it frees, one moment at a time in funding order, to a weighed story that still has
    unused raw capacity. A story already granted its full raw capacity never receives any of
    it and never loses any of its own: this never re-asks `parts.allocate` with a different
    capacity for anyone, so no other story's grant can move because of this story's fold.
    """
    final_grant = dict(pre_grant)
    over_granted: set[str] = set()
    freed = 0
    for s in stories:
        key = s["key"]
        distinct_count = len(distinct[key])
        if pre_grant[key] > distinct_count:
            freed += pre_grant[key] - distinct_count
            final_grant[key] = distinct_count
            over_granted.add(key)
    recipients = [
        s
        for s in stories
        if s["weight"] in WEIGHED_STORY_WEIGHTS and final_grant[s["key"]] < len(offered[s["key"]])
    ]
    progressed = bool(recipients)
    while freed > 0 and progressed:
        progressed = False
        for s in recipients:
            if freed <= 0:
                break
            key = s["key"]
            if final_grant[key] < len(offered[key]):
                final_grant[key] += 1
                freed -= 1
                progressed = True
        recipients = [s for s in recipients if final_grant[s["key"]] < len(offered[s["key"]])]
    return final_grant, over_granted


def capacity_choices(
    stories: Sequence[Mapping[str, Any]],
    story_units: Mapping[str, list[dict]],
    unit_by_asset: Mapping[str, tuple[Any, dict]],
    parts: PartitionedSlots,
    slots: int,
    hash_alike: PairLooksAlike | None,
    scene_alike: PairLooksAlike | None,
    close_family_of: Callable[[str], Collection[str]] = lambda _asset: (),
    **picking,
) -> tuple[dict[str, list[DepictedChoice]], dict[str, int], frozenset[str]]:
    """Every story's capacity: the capture groups offered, what is left once a further group
    that only repeats one kept is folded into it (`distinct_choices`), and which stories the
    same scene question is worth asking again later, at depth.

    A story's own raw, unfolded capacity decides every story's grant first (`pre_grant`, the
    same `parts.allocate` call the rest of the film already runs). Only a story whose grant
    this way exceeds its distinct count is capped and folded; the slack it frees moves to a
    weighed story with unused raw room, in funding order (`_spill_folded_slack`), never by
    asking `parts.allocate` again with anyone's capacity changed. The story that receives it
    still offers all its moments, and `parts` holds it to its new grant (`hold_to`).

    The third value is the set of stories a depth frame can still be refused on scene print
    alone (`LookAlikeCheck.shows_something_new`): the ones the fold touched, and the ones
    already granted their whole raw capacity, since a depth frame for either can only be a
    further picture of a moment already shown, never a distinct one. A story with capacity
    to spare never asked this of a depth frame before this existed, and still never does.
    """
    offered = _capture_group_choices(stories, story_units, **picking)
    _seat_flagged_voices(stories, story_units, offered, parts, **picking)
    groups_offered = {s["key"]: len(offered[s["key"]]) for s in stories}
    if hash_alike is None is scene_alike:
        return offered, groups_offered, frozenset()
    pre_grant, _partition_grants = parts.allocate(stories, offered, slots)
    # Past its grant a story's fold cannot change anything below, so it stops there.
    distinct = {
        s["key"]: distinct_choices(
            offered[s["key"]],
            unit_by_asset,
            s["key"],
            hash_alike,
            scene_alike,
            close_family_of,
            limit=pre_grant[s["key"]],
        )
        for s in stories
    }
    saturated = frozenset(
        s["key"] for s in stories if pre_grant[s["key"]] == groups_offered[s["key"]]
    )
    if all(len(distinct[s["key"]]) == len(offered[s["key"]]) for s in stories):
        return offered, groups_offered, saturated
    final_grant, over_granted = _spill_folded_slack(stories, pre_grant, offered, distinct)
    # A recipient keeps every moment it offers; only how many of them it may use is bounded, or
    # the moments past its grant, its last days, would leave before any pick. A story neither
    # folded nor spilled into is not held to anything, so nothing about it moves.
    parts.hold_to(
        {
            key: grant
            for key, grant in final_grant.items()
            if key not in over_granted and pre_grant[key] != grant < len(offered[key])
        }
    )
    gated = {
        s["key"]: (distinct[s["key"]] if s["key"] in over_granted else offered[s["key"]])
        for s in stories
    }
    return gated, groups_offered, frozenset(over_granted) | saturated
