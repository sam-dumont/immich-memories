"""A film about one person runs through their face, day after day, and ends on a photo it already
has: the last one, face still in its place, opens to the whole of it, which then stands.

It takes that photo alone, where the film has it, and all the other faces are photos the film left
out. There is one run in a film, or none.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from itertools import groupby

from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.cut import SettledCut
from immich_memories.analysis.dynamic.group_times import CLOSES, SHOWN
from immich_memories.analysis.dynamic.rules import TIME_PASSES, opens_on
from immich_memories.analysis.dynamic.timing import PLANNED_BEAT_SECONDS
from immich_memories.analysis.dynamic.units import GROUP, Need, Picture, Unit
from immich_memories.analysis.stories.shortlist import spread_evenly
from immich_memories.analysis.structure.group_material import FacesInTime
from immich_memories.processing.face_run import FACE_RUN, FACES

__all__ = ["FacePassage", "face_passage", "face_unit"]

# Seconds for a face, and beats for the last ones, which stay longer.
_A_FACE, _LAST_ONES, _LEAST_BEATS = 0.125, 2, 8
# Beats for the photo at the end: it opens for two and a half of them, and then stands.
_OPENED, _OPENED_AT_LEAST = 9.0, 7.0
# With fewer, each would stay longer than a glance.
_LEAST_FACES = 24


class FacePassage:
    """Makes the film's one run of faces."""

    # It has no picture of its own in mind: the film looks for the faces.
    extra_pictures: tuple[str, ...] | None = ()

    def units(self, cut: SettledCut) -> Iterator[Unit]:
        run = cut.material.faces
        here = {shot.asset_id: shot for shot in cut.shots}
        # A card would be read over the faces: there is no text on them.
        if run is None or run.last not in here or here[run.last].card:
            return
        # The search looks at the whole period; the film may start later in it. A photo counts by
        # its own clock, as the film's shots do.
        began = opens_on(cut.shots[0])
        of_the_film = tuple(row for row in run.pictures if row.taken.replace(tzinfo=None) >= began)
        # Several counts take the same number of beats. Offer the most faces for each length,
        # longest first, so the first run that fits spans the whole period.
        counts = range(len(of_the_film), _LEAST_FACES - 1, -1)
        for _, same_length in groupby(counts, _opens_after):
            faces = tuple(spread_evenly(of_the_film, next(same_length)))
            yield face_unit(replace(run, pictures=faces), starred=here[run.last].favourite)


def face_passage(film: FilmContext) -> FacePassage | None:
    return FacePassage() if film.may_have(FACE_RUN) else None


def _opens_after(count: int) -> float:
    lasts = round((count + 1) * _A_FACE / PLANNED_BEAT_SECONDS) + _LAST_ONES
    return float(max(_LEAST_BEATS, lasts))


def face_unit(run: FacesInTime, *, starred: bool = False) -> Unit:
    """The run as a unit: the faces before the film's photo, which comes in with its own face."""
    count = len(run.pictures)
    opens = _opens_after(count)
    faces = [Picture(row.asset_id, "extra", taken_at=row.taken.isoformat()) for row in run.pictures]
    last = Picture(run.last, enters=opens, starred=starred, options={SHOWN: CLOSES})
    return Unit(
        GROUP,
        (*faces, last),
        effect=FACE_RUN,
        needs=tuple(
            Need(number, opens + _OPENED_AT_LEAST, opens + _OPENED)
            for number in range(count + 1, min(_LEAST_FACES, count), -1)
        ),
        options={
            TIME_PASSES: True,
            FACES: {row.asset_id: run.places[row.asset_id].as_record() for row in (*faces, last)},
        },
    )
