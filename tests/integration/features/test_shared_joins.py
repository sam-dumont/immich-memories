"""The film's own joins, from the settled cut to the finished file.

The app puts one on a cut about every 18 seconds, which is few in a short film. So the child
asks for one at every cut, each kind in turn; everything after that is the app's own. One test
leaves the choice to the app.
"""

from __future__ import annotations

import json

import pytest

from immich_memories.processing.drawn_joins import DRAWN_JOINS, FOUND_JOINS
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.film_slice import make_film
from tests.integration.features.join_films import (
    _EVERYWHERE,
    _TRIP,
    _YEAR,
    _assert_every_join_is_drawn,
)

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")


@pytest.mark.feature("render.shared-joins")
def test_each_kind_of_join_is_in_the_film_and_there_again_when_it_is_made_again(
    tmp_path, library, outbound_trap: OutboundTrap
):
    film = make_film(
        tmp_path, library, *_YEAR, "--duration", "75", effects=_EVERYWHERE, env=outbound_trap.env()
    )

    assert _assert_every_join_is_drawn(film) == DRAWN_JOINS - FOUND_JOINS
    assert _assert_every_join_is_drawn(film.again()) == DRAWN_JOINS - FOUND_JOINS


@pytest.mark.feature("render.shared-joins")
def test_joins_beside_a_card_a_pair_and_a_video_are_drawn(
    tmp_path, library, outbound_trap: OutboundTrap
):
    # Let the trip run long enough for both tall stills and the wide ones to make the cut.
    trip = (*_TRIP, "--duration", "120")
    film = make_film(tmp_path, library, *trip, effects=_EVERYWHERE, env=outbound_trap.env())

    beside = {near for unit in film.plan.units for near in unit.options["beside"]}
    assert beside >= {"photo", "pair", "card", "video"}, film.plan.units
    _assert_every_join_is_drawn(film)


@pytest.mark.feature("render.shared-joins")
def test_the_app_finds_a_join_by_itself_and_the_film_shows_it(
    tmp_path, library, outbound_trap: OutboundTrap
):
    film = make_film(
        tmp_path, library, *_YEAR, "--duration", "75", effects="", env=outbound_trap.env()
    )

    _assert_every_join_is_drawn(film)


@pytest.mark.feature("render.shared-joins")
def test_effects_off_leaves_the_film_without_any(tmp_path, library, outbound_trap: OutboundTrap):
    from immich_memories.analysis.dynamic.saved import DYNAMIC_PLAN_FILE
    from immich_memories.processing.render_inputs import RENDER_INPUTS_FILE
    from tests.integration.features.real_editor import home_on, run
    from tests.integration.features.scripted_preparation import _SCRIPTED_PREPARATION

    off = {"IMMICH_MEMORIES_EFFECTS__LEVEL": "off"}
    home = home_on(tmp_path / "home", library, outbound_trap.env() | off)
    result = run(
        home, "generate", *_YEAR, "--duration", "30", "--no-music", "--quiet", "--no-render",
        child=_EVERYWHERE + _SCRIPTED_PREPARATION,
    )  # fmt: skip

    assert result.returncode == 0, result.explain()
    assert not list((tmp_path / "home").rglob(DYNAMIC_PLAN_FILE))
    # Its shots join as they did before there were effects: read from the shots, not cut.
    [cut] = (tmp_path / "home").rglob(RENDER_INPUTS_FILE)
    assert json.loads(cut.read_text())["binding"]["policy"]["transition"] == "smart"
