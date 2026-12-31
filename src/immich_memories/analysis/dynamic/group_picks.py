"""Which extra pictures a group shows, out of those that have something in common with its photos.

They go with the group's own photos: they look like them, or were taken around them. What counts
is always their place among the others on offer, never a number of minutes or days, so it says the
same of an afternoon and of twenty years. In a film of one event they show some of everything
instead, each unlike the ones before it: a concert would otherwise fill a group with the same
stage.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import datetime
from statistics import mean

from immich_memories.analysis.structure.group_material import (
    SCENERY,
    STRANGERS,
    ExtraPicture,
    FilmPhoto,
    GroupMaterial,
)

__all__ = ["picked"]

# Without a scene print, two pictures taken closer than this are taken for the same one.
_SECONDS_APART = 20.0


def picked(
    extras: Sequence[ExtraPicture],
    photos: Sequence[FilmPhoto],
    most: int,
    material: GroupMaterial,
    *,
    shape: str | None = None,
) -> list[ExtraPicture]:
    """The pictures to show beside these photos, the best first: the starred ones before all others,
    then of each kind about as many as the film itself shows, one of empty scenery at most, strangers
    last. Among those, the `shape` of the places, going with the group, being good and having light
    all weigh the same."""
    everything = material.one_event
    left = [extra for extra in extras if _can_be_told_apart(extra, photos, material)]
    chosen: list[ExtraPicture] = []
    shown = Counter(photo.moment for photo in photos)
    good = _standing(left, lambda extra: extra.quality)
    light = _standing(left, lambda extra: -extra.dark)
    near = _standing(left, lambda extra: -_seconds_from(photos, extra))
    while left and len(chosen) < most:
        group: tuple[FilmPhoto | ExtraPicture, ...] = (*photos, *chosen)
        way = -1 if everything else 1
        fits = _standing(left, lambda extra: way * _likeness(extra, group, material))  # noqa: B023
        due = _kinds_due(left, chosen, material.kinds)

        def order(extra: ExtraPicture) -> tuple[float, ...]:
            worth = (
                (shape is not None and extra.shape == shape)
                + good[extra]
                + light[extra]
                + fits[extra]  # noqa: B023
                + (0.0 if everything else near[extra])
            )
            return (
                extra.starred,
                due[extra],  # noqa: B023
                extra.who != STRANGERS,
                -shown[extra.moment] if everything else 0,
                worth,
            )

        best = max(left, key=order)
        chosen.append(best)
        shown[best.moment] += 1
        left = [
            extra
            for extra in left
            if extra is not best
            and not extra.who == best.who == SCENERY
            and _can_be_told_apart(extra, [best], material)
        ]
    return chosen


def _can_be_told_apart(
    extra: ExtraPicture, others: Iterable[FilmPhoto | ExtraPicture], material: GroupMaterial
) -> bool:
    """Whether two pictures aren't the same twice, as far as anybody knows. What was compared was
    compared when it was offered; for the rest only the time tells."""
    return all(
        material.likeness(extra.asset_id, other.asset_id) is not None
        or abs((_clock(extra) - _clock(other)).total_seconds()) >= _SECONDS_APART
        for other in others
    )


def _standing(
    pictures: Sequence[ExtraPicture], measure: Callable[[ExtraPicture], float]
) -> dict[ExtraPicture, float]:
    """The share of the others each one is above, 0 to 1."""
    found = {picture: measure(picture) for picture in pictures}
    rank = {value: n for n, value in enumerate(sorted(set(found.values())))}
    return {picture: rank[value] / max(1, len(rank) - 1) for picture, value in found.items()}


def _seconds_from(photos: Sequence[FilmPhoto], extra: ExtraPicture) -> float:
    return min(
        (abs((_clock(extra) - _clock(photo)).total_seconds()) for photo in photos), default=0.0
    )


def _likeness(
    extra: ExtraPicture, group: Iterable[FilmPhoto | ExtraPicture], material: GroupMaterial
) -> float:
    found = [material.likeness(extra.asset_id, other.asset_id) for other in group]
    known = [likeness for likeness in found if likeness is not None]
    return mean(known) if known else 0.0


def _kinds_due(
    left: Iterable[ExtraPicture], chosen: Sequence[ExtraPicture], kinds: Mapping[str, int]
) -> dict[ExtraPicture, float]:
    """How much each picture's kind is due next, so that a group has the kinds of the film in about
    the film's own proportions, whatever they are."""
    had = Counter(extra.kind for extra in chosen)
    return {extra: kinds.get(extra.kind, 0) / (1 + had[extra.kind]) for extra in left}


def _clock(picture: FilmPhoto | ExtraPicture) -> datetime:
    return picture.taken.replace(tzinfo=None)
