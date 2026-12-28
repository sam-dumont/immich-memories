"""The same person in the same place, on other days: which pictures of them make such a run.

What changes from one picture to the next is the time, so the clothes and the place may be any. What
has to be the same is the person's outline: one limit on how much of it two pictures share, asked of
every two of a run. It was set on some films and checked on others: a little looser, standing
goes with sitting. Fewer than three pictures are no run, and most films have none.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from itertools import chain, zip_longest

from immich_memories.photos.body_outlines import Body, Box, likeness
from immich_memories.processing.group_person import Framed, stand_for

__all__ = [
    "LEAST_PICTURES",
    "MOST_PICTURES",
    "MOST_READ",
    "Candidate",
    "Posed",
    "could_show_a_body",
    "person_runs",
    "reading_order",
]

LEAST_PICTURES, MOST_PICTURES = 3, 7
# How much two outlines have to share.
_ALIKE = 0.78
# Days between two pictures of a run, at least.
_DAYS_APART = 7
# How many photos are read for one film. More find more runs, and a film shows one.
MOST_READ = 300
# A face this high in the photo's height, with this many of it free below, may have a body there.
_LEAST_FACE, _MOST_FACE, _ROOM_BELOW = 0.06, 0.22, 3.0
# A face nearer to the top than this is no better: the head may be cut off.
_HIGH_ENOUGH = 0.12


@dataclass(frozen=True, slots=True)
class Candidate:
    """A photo with the person's face on it: width over height, and where the face is."""

    asset_id: str
    taken: datetime
    aspect: float
    face: Box


@dataclass(frozen=True, slots=True)
class Posed:
    """A photo with the person whole on it."""

    asset_id: str
    taken: datetime
    aspect: float
    body: Body


def could_show_a_body(face: Box) -> bool:
    high = face[3] - face[1]
    return _LEAST_FACE <= high < _MOST_FACE and 1 - face[3] >= _ROOM_BELOW * high


def reading_order(photos: Sequence[Candidate]) -> list[Candidate]:
    """The photos worth reading: the likeliest of each week, then the second of each, up to
    the most one film reads. The face is high up and in the middle where a whole body is."""

    def likely(photo: Candidate) -> tuple[float, str]:
        left, top, right, _ = photo.face
        return max(top, _HIGH_ENOUGH) + 0.5 * abs((left + right) / 2 - 0.5), photo.asset_id

    weeks: dict[int, list[Candidate]] = defaultdict(list)
    for photo in photos:
        weeks[photo.taken.toordinal() // 7].append(photo)
    ranked = (sorted(weeks[week], key=likely) for week in sorted(weeks))
    rounds = [[one for one in row if one is not None] for row in zip_longest(*ranked)]
    order: list[Candidate] = []
    for row in rounds:
        left = MOST_READ - len(order)
        # The last round may not fit: some from all along it, never only the first weeks.
        order += row if len(row) <= left else [row[n * len(row) // left] for n in range(left)]
    return order


def could_make_a_run(taken: Iterable[datetime]) -> bool:
    """Whether photos of these times are of enough days, each far enough from the last, for a run."""
    days = 0
    last: date | None = None
    for day in sorted({time.date() for time in taken}):
        if last is None or (day - last).days >= _DAYS_APART:
            days, last = days + 1, day
    return days >= LEAST_PICTURES


def person_runs(
    pictures: Sequence[Posed],
    canvas: tuple[float, float],
    copies: Callable[[str, str], bool],
) -> list[list[Posed]]:
    """Every run these pictures make, the longest first, none with a picture of another one.

    The person has one place on the screen for a whole run, so pictures that share none are no
    run, however alike the person is on them.
    """
    order = sorted(pictures, key=lambda row: (row.taken, row.asset_id))
    alike = _likenesses(order)
    free = set(range(len(order)))
    runs: list[list[Posed]] = []
    while True:
        found = [_around(n, order, alike, free, canvas, copies) for n in sorted(free)]
        best = max(found, key=lambda run: (len(run), _sameness(run, alike)), default=[])
        if len(best) < LEAST_PICTURES:
            return runs
        free -= set(best)
        runs.append([order[n] for n in sorted(best)])


def _likenesses(order: Sequence[Posed]) -> dict[int, dict[int, float]]:
    alike: dict[int, dict[int, float]] = defaultdict(dict)
    for n, one in enumerate(order):
        for m in range(n + 1, len(order)):
            if (order[m].taken.date() - one.taken.date()).days < _DAYS_APART:
                continue
            share = likeness(one.body, order[m].body)
            if share >= _ALIKE:
                alike[n][m] = alike[m][n] = share
    return alike


def _around(
    first: int,
    order: Sequence[Posed],
    alike: dict[int, dict[int, float]],
    free: set[int],
    canvas: tuple[float, float],
    copies: Callable[[str, str], bool],
) -> list[int]:
    """The pictures that go with this one and with each other, the most alike first."""
    run = [first]
    beside = sorted(free & alike[first].keys(), key=lambda n: (-alike[first][n], n))
    if len(beside) + 1 < LEAST_PICTURES:
        return run
    for n in beside:
        if len(run) == MOST_PICTURES:
            break
        if (
            all(n in alike[other] for other in run)
            and stand_for([Framed(order[m].aspect, order[m].body) for m in (*run, n)], canvas)
            and not any(copies(order[n].asset_id, order[other].asset_id) for other in run)
        ):
            run.append(n)
    return run


def _sameness(run: Sequence[int], alike: dict[int, dict[int, float]]) -> float:
    pairs = list(chain.from_iterable((alike[n][m] for m in run if m > n) for n in run))
    return sum(pairs) / len(pairs) if pairs else 0.0
