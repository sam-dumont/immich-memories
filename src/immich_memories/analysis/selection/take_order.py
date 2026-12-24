"""The order the rules take a story's moments in, when nobody is asked.

The tiers come best first (the owner's stars, then moments with people the library knows, then
strangers), each in capture order. A story takes them evenly across its span. A story held to a
grant smaller than its moments (`selection.capacity`) also takes one of each day before a
second of any: the grant says how many moments it shows, never which of its days.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Sequence

from immich_memories.analysis.stories.shortlist import DepictedChoice, spread_evenly

Tiers = Sequence[Sequence[DepictedChoice]]


def spread_by_tier(tiers: Tiers, n: int) -> list[DepictedChoice]:
    """Every moment: a grant of ``n`` spread across the best tiers first, then what it passed
    over, for when one of them cannot be placed."""
    preferred: list[DepictedChoice] = []
    ahead = 0
    for tier in tiers:
        preferred.extend(spread_evenly(tier, max(0, n - ahead)))
        ahead += len(tier)
    return _then_the_rest(preferred, tiers)


def one_per_day_first(tiers: Tiers, n: int, shown: Collection[str] = ()) -> list[DepictedChoice]:
    """Every moment, a day not yet ``shown`` before a second moment of any day.

    The days with a moment of the best tier come first; more of them than ``n`` are themselves
    taken evenly. What the days leave of the grant is spread by tier.
    """
    days = set(shown)
    picked: list[DepictedChoice] = []
    for tier in tiers:
        by_day: dict[str, list[DepictedChoice]] = {}
        for c in tier:
            by_day.setdefault(c.taken[:10], []).append(c)
        leads = [spread_evenly(of_day, 1)[0] for day, of_day in by_day.items() if day not in days]
        picked.extend(spread_evenly(leads, n - len(picked)))
        days.update(by_day)
    left = [[c for c in tier if c not in picked] for tier in tiers]
    return [*picked, *spread_by_tier(left, n - len(picked))]


def with_its_days(
    sample: Sequence[DepictedChoice],
    choices: Sequence[DepictedChoice],
    grant: int,
    *,
    starred: Callable[[DepictedChoice], bool],
) -> list[DepictedChoice]:
    """A story's sample, plus the moments its grant needs to show each of its days."""
    tiers = [c for c in choices if starred(c)], [c for c in choices if not starred(c)]
    known = {c.key for c in sample}
    missing = [c for c in one_per_day_first(tiers, grant)[:grant] if c.key not in known]
    return sorted([*sample, *missing], key=lambda c: c.taken)


def _then_the_rest(preferred: list[DepictedChoice], tiers: Tiers) -> list[DepictedChoice]:
    return [*preferred, *(c for tier in tiers for c in tier if c not in preferred)]
