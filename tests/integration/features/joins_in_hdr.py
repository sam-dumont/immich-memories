"""What the joins of a finished HDR film are measured by: the shots beside them, and the light they
leave."""

from __future__ import annotations

import platform
from collections.abc import Iterator, Mapping

import numpy as np
import pytest

from immich_memories.processing.drawn_joins import COLOUR, DRAWN_JOINS, FOUND_JOINS, INSET
from immich_memories.titles.kernel_backend_probe import gpu_backend
from tests.integration.features.cuts import story_of
from tests.integration.features.film_slice import FilmSlice
from tests.integration.features.group_films import Film
from tests.integration.features.hdr_effects import (
    AS_LIGHT,
    FADES,
    JOINS,
    KINDS,
    SAME,
)
from tests.integration.features.hdr_films import (
    STANDARD,
    behind_an_inset,
    frame_at,
    plain_colours,
    round_a_shape,
    share_of,
    soft_ground,
)
from tests.integration.features.mixed_colours import (
    assert_as_in_a_standard_film,
    video_values,
    way_of_mixing,
    way_to_white,
)

# Seconds of a film at which its title is out of its white, with all its words.
_TITLE_STANDS = (1.0, 1.4, 1.8, 2.2, 2.6)


def assert_a_join_meets_the_shots_beside_it(hdr_film: Film, transfer: str) -> None:
    colours = plain_colours(hdr_film("", transfer), KINDS[transfer])
    made = hdr_film(JOINS, transfer)

    drawn = set()
    for effect, at, before, after in _joins(made, KINDS[transfer]):
        if before not in colours or after not in colours:
            continue
        # The longest join starts 1.5 seconds before its cut, and the last ends one after it.
        first, last = frame_at(made.film, at - 1.7), frame_at(made.film, at + 1.1)
        seen = share_of(first, colours[before], SAME), share_of(last, colours[after], SAME)
        print(effect, at, before, after, seen)
        assert min(seen) >= 0.3, (effect, at, before, after, seen)
        drawn.add(effect)
    assert drawn == DRAWN_JOINS - FOUND_JOINS


def assert_an_inset_leaves_its_light_behind_it(hdr_film: Film, transfer: str) -> None:
    """It takes a fifth of the values of ordinary video, which leaves 59 % of the light."""
    made = hdr_film(JOINS, transfer)

    cuts = [at for effect, at, *_beside in _joins(made, KINDS[transfer]) if effect == INSET]
    left = [behind_an_inset(made.film, at, transfer) for at in cuts]
    print("behind an inset", transfer, left)
    assert left
    assert all(0.54 <= light <= 0.65 for light in left), left


def assert_the_bands_round_a_colour_shape_are_as_light(hdr_film: Film, transfer: str) -> None:
    colours = plain_colours(hdr_film("", transfer), KINDS[transfer])
    made = hdr_film(JOINS, transfer)

    off = []
    for effect, at, before, after in _joins(made, KINDS[transfer]):
        # A video beside it moves, so its own colours would count as bands.
        if effect == COLOUR and before in colours and after in colours:
            band = round_a_shape(made.film, at, transfer)
            print("round a shape", transfer, after, band, soft_ground(colours[after], transfer))
            off += [] if band is None else [abs(band - soft_ground(colours[after], transfer))]
    assert off
    assert max(off) <= AS_LIGHT, off


def assert_a_fade_goes_evenly(hdr_film: Film, transfer: str) -> None:
    made = hdr_film(FADES, transfer)

    shots = story_of(made.home, str(made.cut["__run_id__"]))
    way = way_of_mixing(made.film, [shot.at for shot in shots[1:]], transfer)
    print("mixed", transfer, way)
    assert way is not None and abs(way) <= 0.25, way


def assert_the_ending_goes_evenly_to_white(hdr_film: Film, transfer: str) -> None:
    way = way_to_white(hdr_film(FADES, transfer).film, transfer)
    print("ending", transfer, way)
    assert abs(way) <= 0.25, way


def assert_the_title_shades_its_picture_as_in_a_standard_film(
    hdr_film: Film, transfer: str
) -> None:
    """At moments, not frame by frame: one film may have 25 frames a second and the other 30."""
    if not gpu_backend(platform.system())[0]:
        # There the title of a standard film is darker, and an HDR one looks as with a chip:
        # tests/integration/titles/test_cpu_title_levels.py.
        pytest.skip("the two titles are only drawn alike on a graphics chip")
    films = {kind: hdr_film(FADES, kind).film for kind in (transfer, STANDARD)}
    seen, wanted = (
        video_values(np.stack([frame_at(film, at) for at in _TITLE_STANDS]).astype(float), kind)
        * 255
        for kind, film in films.items()
    )
    # The corners are lighter than what is behind the words, in the standard film too.
    middle = wanted[:, 30:40, 30:66].mean()
    assert wanted[:, :8, :8].mean() - middle > 15
    assert_as_in_a_standard_film(f"title {transfer}", seen, wanted)


def _joins(
    made: FilmSlice, kind_of: Mapping[str, tuple[int, bool]]
) -> Iterator[tuple[str, float, tuple | None, tuple | None]]:
    """Each join: what it is, when it cuts, and the kinds of the two stills beside it."""
    shots = story_of(made.home, str(made.cut["__run_id__"]))
    order = [row["asset_id"] for row in made.cut["carriers"]]
    for unit in made.plan.units:
        before, after = unit.chosen
        yield unit.effect, shots[order.index(after)].at, kind_of.get(before), kind_of.get(after)
