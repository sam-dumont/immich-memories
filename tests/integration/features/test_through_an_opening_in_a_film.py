"""The film goes through the arch on one photo into its next photo, in the finished file."""

from __future__ import annotations

import numpy as np
import pytest

from immich_memories.processing.drawn_joins import OPENING
from tests.drawn_openings import HORIZON
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.film_slice import make_film, stretches_apart, with_ready
from tests.integration.features.opening_films import (
    ALLOWS_IT,
    ARCH,
    ASIDE,
    ASKED,
    DAY,
    HEAVY_ONES,
    MODEL,
    NEXT,
    NO_OTHERS,
    NOBODY_LOOKS,
    PHONE,
    PLAIN_MACHINE,
    THIS_MACHINE,
    WALL,
    WITH_SOMEBODY,
    follow,
    horizon_of,
    is_colour,
    openings_of,
    small_frames,
    through_it,
)

pytestmark = [
    pytest.mark.fake_immich_only("films a fake Immich of its own"),
    pytest.mark.feature("render.found-joins"),
]


@pytest.mark.parametrize("month_with_arch", [(ARCH, None)], ids=["arch"], indirect=True)
@pytest.mark.parametrize(
    "machine", [THIS_MACHINE, PLAIN_MACHINE], ids=["this-machine", "no-gpu-no-llm"]
)
def test_the_film_goes_through_the_arch_and_the_same_way_again(
    tmp_path, month_with_arch, outbound_trap: OutboundTrap, machine
):
    env = outbound_trap.env() | machine
    film, plain, twice = (
        make_film(
            tmp_path / name,
            month_with_arch,
            *ASKED,
            effects=ALLOWS_IT + MODEL + NO_OTHERS + more,
            env=env,
        )
        for name, more in (("film", ""), ("plain", NOBODY_LOOKS), ("twice", ""))
    )

    shots = [(row["asset_id"], row["seconds"]) for row in film.cut["carriers"]]
    said = [line for line in film.result.output.splitlines() if "opening" in line]
    assert [join.chosen for join in openings_of(film)] == [("march-arch", "march-evening")], (
        shots,
        said,
    )
    assert shots == [(row["asset_id"], row["seconds"]) for row in plain.cut["carriers"]]
    assert abs(film.seconds - plain.seconds) < 0.05
    # The evening shows in the arch for a while, and never on a straight cut.
    between = through_it(film)
    assert len(between) >= 12 and not through_it(plain)
    # The wall goes away steadily, and the horizon stays where it is while it does.
    walls = np.array([is_colour(frame, WALL).mean() for frame in between])
    assert walls[0] > 0.2 and walls[-1] < 0.1 and np.diff(walls).max() < 0.02, walls
    heights = np.array([horizon_of(frame) for frame in between])
    assert np.abs(np.diff(heights)).max() < 0.02, heights
    assert heights[0] == pytest.approx(HORIZON, abs=0.05), heights
    # The same request gives the same film.
    assert twice.plan == film.plan and not stretches_apart(film.film, twice.film, 3)


@pytest.mark.parametrize(
    "month_with_arch", [(ASIDE, None, NEXT, PHONE)], ids=["aside"], indirect=True
)
def test_a_phone_photo_is_cropped_around_the_arch_the_film_goes_through(
    tmp_path, month_with_arch, outbound_trap: OutboundTrap
):
    env = outbound_trap.env() | HEAVY_ONES
    film = make_film(
        tmp_path, month_with_arch, *ASKED, effects=ALLOWS_IT + MODEL + NO_OTHERS, env=env
    )

    assert [join.chosen for join in openings_of(film)] == [("march-arch", "march-evening")]
    # Cropped at its middle the photo loses a side of the arch, and the film cuts.
    assert len(through_it(film)) >= 12
    # Before the camera goes in, the wall stands on both sides of the whole arch.
    still = [frame for frame in small_frames(film) if is_colour(frame, DAY).mean() > 0.2]
    sides = is_colour(still[len(still) // 2], WALL)[100:180]
    assert sides[:, :4].mean() > 0.9 and sides[:, -4:].mean() > 0.9, sides.mean(0)


@pytest.mark.parametrize(
    "month_with_arch", [(WITH_SOMEBODY, None)], ids=["somebody-in-it"], indirect=True
)
def test_with_somebody_in_the_arch_the_film_cuts(
    tmp_path, month_with_arch, outbound_trap: OutboundTrap
):
    film = make_film(
        tmp_path,
        month_with_arch,
        *ASKED,
        effects=ALLOWS_IT + MODEL + NO_OTHERS,
        env=outbound_trap.env() | HEAVY_ONES,
    )

    assert follow(film) and not openings_of(film) and not through_it(film)


@pytest.mark.parametrize("month_with_arch", [(ARCH, None)], ids=["arch"], indirect=True)
def test_without_the_model_the_film_cuts_and_one_line_says_so(
    tmp_path, month_with_arch, outbound_trap: OutboundTrap
):
    film = make_film(
        tmp_path,
        month_with_arch,
        *ASKED,
        effects=ALLOWS_IT + with_ready(OPENING) + NO_OTHERS,
        env=outbound_trap.env() | HEAVY_ONES,
    )

    assert follow(film) and not openings_of(film) and not through_it(film)
    assert film.result.output.count("Nobody can say who is in an opening") == 1


@pytest.mark.parametrize("month_with_arch", [(ARCH, None)], ids=["arch"], indirect=True)
def test_on_basic_the_film_cuts_and_looks_for_no_opening(
    tmp_path, month_with_arch, outbound_trap: OutboundTrap
):
    """The join is too heavy for a small machine, so that film doesn't pay for the search."""
    film = make_film(
        tmp_path,
        month_with_arch,
        *ASKED,
        effects=MODEL + NO_OTHERS,
        env=outbound_trap.env(),
    )

    assert follow(film) and not openings_of(film) and not through_it(film)
    assert "Looked for an opening" not in film.result.output
