"""What pictures have in common, so a group of them has a subject.

Pictures of the same days are no subject. An outing is one: the app's own happening, one stretch
of time in one area, with every moment of it. So is a person somebody named, or a town. A person or
town that most of the film shows sets nothing apart: in a film about somebody, everything is them.
A film about one event has that for a subject, all of it.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Sequence
from itertools import chain
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from immich_memories.analysis.film.material import Wall
    from immich_memories.api.models import Asset

__all__ = ["picture_ties"]


def picture_ties(
    shots: Sequence[Asset], others: Iterable[Asset], wall: Wall, *, one_event: bool = False
) -> dict[str, tuple[str, ...]]:
    """By picture, everything another one can share with it, for these shots of a film and the
    pictures beside them. One that shares nothing isn't there."""
    if one_event:
        return {asset.id: ("event",) for asset in (*shots, *others)}
    in_shots = Counter(chain.from_iterable(_on_it(shot, wall) for shot in shots))
    everywhere = {tie for tie, times in in_shots.items() if 2 * times > len(shots)}
    ties = {}
    for asset in (*shots, *others):
        outing = wall.family_of_moment.get(wall.moment_of_asset.get(asset.id, ""))
        shared = sorted(_on_it(asset, wall) - everywhere)
        if found := (*((f"outing {outing}",) if outing else ()), *shared):
            ties[asset.id] = found
    return ties


def _on_it(asset: Asset, wall: Wall) -> set[str]:
    moment = wall.moment_of_asset.get(asset.id, "")
    people = {f"person {person.id}" for person in asset.people if person.name}
    return people | {f"place {place}" for place in wall.moment_places.get(moment, ())}
