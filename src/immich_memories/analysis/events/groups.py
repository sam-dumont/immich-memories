"""The outings a film's pictures are from: the app's grouping by time and place, opened up to the
pace of a day out, with the pictures that can't say where or when they were taken left aside.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping
from datetime import timedelta
from itertools import chain
from typing import TYPE_CHECKING

from immich_memories.analysis.corpus.moment_grouping import (
    EPISODE_WINDOW_MINUTES,
    MOMENT_RADIUS_METRES,
    group_by_time_and_place,
    metres_between,
)

if TYPE_CHECKING:
    from immich_memories.api.models import Asset

# From one picture to the next, a bicycle in ninety minutes included. The dinner in another town
# comes after a longer pause, and what was taken at home is left out by the caller.
_STEP_METRES = 25_000.0
_LEFT_AFTER = timedelta(hours=1)


def outings_in(
    assets: Iterable[Asset],
    *,
    of_the_household: Callable[[Asset], bool],
    at_home: Callable[[Asset], bool],
) -> list[tuple[Asset, ...]]:
    """The pictures of each outing, in time order.

    A picture without a place joins by its time alone, so only when a household camera took it:
    a forwarded one carries the time a chat app saved it.
    """
    out = [a for a in assets if not at_home(a) and (has_place(a) or of_the_household(a))]
    return list(group_by_time_and_place(out, EPISODE_WINDOW_MINUTES, _STEP_METRES))


def around_their_signs(
    outings: Iterable[tuple[Asset, ...]],
    words_of: Callable[[tuple[Asset, ...]], Mapping[str, frozenset[str]]],
) -> list[tuple[Asset, ...]]:
    """The outings as their signs draw them. `words_of` gives each picture's event words.

    Two of one day that share an event's words are one: a race with two quiet hours in the middle
    is still one race. And an event ends where, past its last sign, somebody stopped taking
    pictures for an hour and went elsewhere: the match after the race is an outing of its own.
    """
    merged: list[tuple[list[Asset], set[str], set[str]]] = []
    for outing in outings:
        read = words_of(outing)
        words, showing = set(chain.from_iterable(read.values())), {i for i in read if read[i]}
        for assets, known, shown_by in merged:
            if words & known and assets[0].local_taken_at.date() == outing[0].local_taken_at.date():
                assets.extend(outing)
                known |= words
                shown_by |= showing
                break
        else:
            merged.append((list(outing), words, showing))
    return [
        part
        for assets, _words, shown_by in merged
        for part in _parts(sorted(assets, key=lambda a: (a.local_taken_at, a.id)), shown_by)
    ]


def _parts(assets: list[Asset], showing: Collection[str]) -> list[tuple[Asset, ...]]:
    """What came before the event, the event, and what came after it."""
    signs = [place for place, asset in enumerate(assets) if asset.id in showing]
    if not signs:
        return [tuple(assets)]
    end = signs[-1] + _until_they_left(assets[signs[-1] :])
    start = signs[0] + 1 - _until_they_left(assets[signs[0] :: -1])
    return [tuple(part) for part in (assets[:start], assets[start:end], assets[end:]) if part]


def _until_they_left(assets: list[Asset]) -> int:
    """How many of these belong with the first: up to a long pause that ends somewhere else."""
    last: tuple[int, Asset] | None = None
    for place, asset in enumerate(assets):
        if not has_place(asset):
            continue
        if last is not None:
            pause = abs(asset.local_taken_at - last[1].local_taken_at)
            if pause > _LEFT_AFTER and _metres(asset, last[1]) > MOMENT_RADIUS_METRES:
                return last[0] + 1
        last = place, asset
    return len(assets)


def _metres(one: Asset, other: Asset) -> float:
    a, b = one.exif_info, other.exif_info
    if a is None or b is None or a.latitude is None or b.latitude is None:
        return 0.0
    return metres_between((a.latitude, a.longitude or 0.0), (b.latitude, b.longitude or 0.0))


def has_place(asset: Asset) -> bool:
    exif = asset.exif_info
    return exif is not None and exif.latitude is not None and exif.longitude is not None
