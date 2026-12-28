"""The joins in a finished HDR film: its HDR marks, the shots beside them, and the light they leave."""

from __future__ import annotations

from collections.abc import Iterator, Mapping

import pytest

from immich_memories.processing.drawn_joins import COLOUR, DRAWN_JOINS, FOUND_JOINS, INSET
from tests.integration.features.cuts import story_of
from tests.integration.features.film_slice import FilmSlice
from tests.integration.features.group_films import Film
from tests.integration.features.hdr_effects import (
    AS_LIGHT,
    JOINS,
    KINDS,
    SAME,
)
from tests.integration.features.hdr_films import (
    HLG,
    PQ,
    behind_an_inset,
    frame_at,
    plain_colours,
    round_a_shape,
    share_of,
    soft_ground,
)

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")


@pytest.mark.feature("hdr.effects")
@pytest.mark.parametrize("transfer", [PQ, HLG], ids=["pq", "hlg"])
def test_a_join_meets_the_shots_beside_it_in_their_own_colours(hdr_film: Film, transfer: str):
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


@pytest.mark.feature("hdr.effects")
@pytest.mark.parametrize("transfer", [PQ, HLG], ids=["pq", "hlg"])
def test_an_inset_leaves_as_much_light_behind_it_as_in_a_standard_film(
    hdr_film: Film, transfer: str
):
    """It takes a fifth of the values of ordinary video, which leaves 59 % of the light."""
    made = hdr_film(JOINS, transfer)

    cuts = [at for effect, at, *_beside in _joins(made, KINDS[transfer]) if effect == INSET]
    left = [behind_an_inset(made.film, at, transfer) for at in cuts]
    print("behind an inset", transfer, left)
    assert left
    assert all(0.54 <= light <= 0.65 for light in left), left


@pytest.mark.feature("hdr.effects")
@pytest.mark.parametrize("transfer", [PQ, HLG], ids=["pq", "hlg"])
def test_the_bands_round_a_colour_shape_are_as_light_as_in_a_standard_film(
    hdr_film: Film, transfer: str
):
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


def _joins(
    made: FilmSlice, kind_of: Mapping[str, tuple[int, bool]]
) -> Iterator[tuple[str, float, tuple | None, tuple | None]]:
    """Each join: what it is, when it cuts, and the kinds of the two stills beside it."""
    shots = story_of(made.home, str(made.cut["__run_id__"]))
    order = [row["asset_id"] for row in made.cut["carriers"]]
    for unit in made.plan.units:
        before, after = unit.chosen
        yield unit.effect, shots[order.index(after)].at, kind_of.get(before), kind_of.get(after)
