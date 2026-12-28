"""Looks among the pictures a film left out for runs of its person (`person_runs`).

It is a search of its own. Pictures of one person in one pose are what the film's check on
repeats keeps out, so here, as in a burst, only a copy is one too many. Every other check stays,
privacy before all.
"""

from __future__ import annotations

import logging
from collections import Counter, defaultdict
from collections.abc import Callable, Iterator, Sequence
from datetime import datetime
from itertools import chain, zip_longest
from typing import Protocol

from immich_memories.analysis.structure.person_runs import (
    LEAST_PICTURES,
    MOST_READ,
    Candidate,
    Posed,
    could_make_a_run,
    could_show_a_body,
    person_runs,
    reading_order,
)
from immich_memories.api.models import Asset
from immich_memories.operations.cut_progress import StageUpdate, announce_stage
from immich_memories.photos.body_outlines import Body, Box
from immich_memories.progress_text import Stage

__all__ = ["Bodies", "all_along", "runs_of_the_person", "the_person"]

logger = logging.getLogger(__name__)

# With fewer photos of somebody, no film had a run of them.
_ENOUGH_PHOTOS = 60
# Faces are asked for one photo at a time: so many photos for each that can be read.
_ASKED_FOR_EACH = 3
# How many runs the film may choose from, for a place in it, and how often one is mended.
_MOST_RUNS, _MOST_TRIES = 4, 12


class Bodies(Protocol):
    """Where people are on a photo (`runtime.film_bodies`)."""

    def ready(self) -> bool: ...

    def face(self, asset: Asset, person_id: str, /) -> Box | None: ...

    def bodies(self, photos: Sequence[Candidate], /) -> dict[str, Body]: ...


def the_person(shots: Sequence[Asset], photos: Sequence[Asset]) -> str | None:
    """Who is on most of the film's shots, if they have a name and enough other photos."""
    seen = Counter(
        person for shot in shots for person in {row.id for row in shot.people if row.name}
    )
    if not seen:
        return None
    person = min(seen, key=lambda one: (-seen[one], one))
    return person if sum(_shows(asset, person) for asset in photos) >= _ENOUGH_PHOTOS else None


def _shows(asset: Asset, person: str) -> bool:
    return any(row.id == person for row in asset.people)


def runs_of_the_person(
    shots: Sequence[Asset],
    photos: Sequence[Asset],
    canvas: tuple[float, float],
    bodies: Bodies,
    copies: Callable[[str, str], bool],
    may_show: Callable[[Asset], bool],
) -> list[list[Posed]]:
    """The runs a film with these shots may show, the best first, from the photos that `may_show`.

    What is asked of a picture before it is shown costs more than its outline, so it is only asked of
    those in a run.
    """
    person = the_person(shots, photos)
    if person is None:
        logger.info("No run of one person: nobody is named on enough photos")
        return []
    if not bodies.ready():
        return []
    announce_stage(StageUpdate(Stage.CUT_ONE_PERSON, verb="Reading"))
    by_id = {asset.id: asset for asset in photos if _shows(asset, person)}
    read = reading_order(_with_a_face(list(by_id.values()), person, bodies))
    if not could_make_a_run(photo.taken for photo in read):
        logger.info("No run of one person: too few photos could show them whole")
        return []
    found = bodies.bodies(read)
    posed = [
        Posed(photo.asset_id, photo.taken, photo.aspect, found[photo.asset_id])
        for photo in read
        if photo.asset_id in found
    ]
    allowed: dict[str, bool] = {}

    def shows(picture: Posed) -> bool:
        if picture.asset_id not in allowed:
            allowed[picture.asset_id] = may_show(by_id[picture.asset_id])
        return allowed[picture.asset_id]

    runs: list[list[Posed]] = []
    for _ in range(_MOST_TRIES):
        runs = person_runs(posed, canvas, copies)[:_MOST_RUNS]
        refused = {row.asset_id for run in runs for row in run if not shows(row)}
        if not refused:
            break
        # Without them the others may go together in another way.
        posed = [row for row in posed if row.asset_id not in refused]
    runs = [run for run in runs if all(shows(row) for row in run)]
    logger.info(
        "Runs of one person: %d photos read, %d with the whole body, %d run(s) of %d or more",
        len(read), len(found), len(runs), LEAST_PICTURES,
    )  # fmt: skip
    return runs


def _with_a_face(photos: Sequence[Asset], person: str, bodies: Bodies) -> list[Candidate]:
    """The photos that could show the whole person, asked for from all over the period."""
    found: list[Candidate] = []
    for asset in list(_by_week(photos))[: _ASKED_FOR_EACH * MOST_READ]:
        if len(found) == MOST_READ:
            break
        if not asset.width or not asset.height:
            continue
        face = bodies.face(asset, person)
        if face is not None and could_show_a_body(face):
            found.append(Candidate(asset.id, _clock(asset), asset.width / asset.height, face))
    return found


def _by_week(photos: Sequence[Asset]) -> Iterator[Asset]:
    weeks: dict[int, list[Asset]] = defaultdict(list)
    for asset in photos:
        weeks[_clock(asset).toordinal() // 7].append(asset)
    rows = (all_along(weeks[week]) for week in sorted(weeks))
    return (one for one in chain.from_iterable(zip_longest(*rows)) if one is not None)


def all_along(photos: Sequence[Asset]) -> list[Asset]:
    """The photos of a few days, those of one moment far apart in the order."""
    ordered = sorted(photos, key=lambda asset: (_clock(asset), asset.id))
    step = max(1, round(len(ordered) ** 0.5))
    return [asset for start in range(step) for asset in ordered[start::step]]


def _clock(asset: Asset) -> datetime:
    return asset.local_taken_at.replace(tzinfo=None)
