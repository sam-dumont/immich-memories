"""Whether a trip is its route: days that travel, each starting where the last one ended."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date
from itertools import pairwise

from immich_memories.tracks import rules
from immich_memories.tracks.files import Place
from immich_memories.tracks.outings import apart


@dataclass(frozen=True)
class DayTravel:
    """What the recordings of one day say about travel: where it began and where it ended."""

    day: date
    metres: float
    origin: Place = field(repr=False)
    finish: Place = field(repr=False)

    @property
    def moves_on(self) -> bool:
        return apart(self.origin, self.finish) > rules.TRAVELS_SHARE * self.metres


def journey_days(days: Iterable[DayTravel], trip_days: int) -> frozenset[date]:
    """The days of the journey, empty when the trip has some outings and no journey."""
    chains = _with_transfers(_chains(sorted(days, key=lambda d: d.day)))
    best = max(chains, key=_length, default=[])
    if not best or not _is_a_journey(best, trip_days):
        return frozenset()
    return frozenset(day.day for day in best)


def _is_a_journey(chain: Sequence[DayTravel], trip_days: int) -> bool:
    whole_short_trip = trip_days == len(chain) == 2 and all(day.moves_on for day in chain)
    if len(chain) < rules.JOURNEY_DAYS and not whole_short_trip:
        return False
    moving = sum(1 for day in chain if day.moves_on)
    return (
        moving >= rules.MOVING_SHARE * len(chain)
        and _length(chain) >= rules.JOURNEY_SHARE_OF_TRIP * trip_days
    )


def _length(chain: Sequence[DayTravel]) -> int:
    return (chain[-1].day - chain[0].day).days + 1 if chain else 0


def _chains(days: Sequence[DayTravel]) -> list[list[DayTravel]]:
    """Runs of days that carry on from each other, from the first that travels to the last."""
    runs: list[list[DayTravel]] = [[days[0]]] if days else []
    for before, after in pairwise(days):
        if _is_next(before, after) and _carries_on(before, after):
            runs[-1].append(after)
        else:
            runs.append([after])
    return [chain for run in runs if (chain := _trimmed(run))]


def _is_next(before: DayTravel, after: DayTravel) -> bool:
    return (after.day - before.day).days <= 1 + rules.REST_DAYS


def _carries_on(before: DayTravel, after: DayTravel) -> bool:
    """From where the last one ended, or within the part a watch that stopped early missed."""
    return apart(before.finish, after.origin) <= rules.TRAVELS_SHARE * before.metres


def _trimmed(run: list[DayTravel]) -> list[DayTravel]:
    """The run less the days before the first that travels and after the last: a jog around the
    hotel the day before setting off isn't the journey."""
    moving = [at for at, day in enumerate(run) if day.moves_on]
    return run[moving[0] : moving[-1] + 1] if moving else []


def _with_transfers(chains: list[list[DayTravel]]) -> list[list[DayTravel]]:
    """Join two halves of one journey with a train ride between them."""
    joined: list[list[DayTravel]] = []
    for chain in chains:
        if (
            joined
            and _is_next(joined[-1][-1], chain[0])
            and min(len(joined[-1]), len(chain)) >= rules.TRANSFER_SIDE_DAYS
        ):
            joined[-1] = [*joined[-1], *chain]
        else:
            joined.append(chain)
    return joined
