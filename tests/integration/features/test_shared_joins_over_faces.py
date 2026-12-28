"""Where the film's own joins don't go: over a face that fills the photo."""

from __future__ import annotations

import pytest

from immich_memories.processing.drawn_joins import COLOUR, INSET
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.film_slice import make_film
from tests.integration.features.join_films import (
    _CLOSE_UPS,
    _PLANNED_ALL_THE_SAME,
    _YEAR,
    _seen,
)

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")


@pytest.mark.feature("render.shared-joins")
def test_a_face_over_half_the_photo_gets_no_shape_and_the_film_its_cuts(
    tmp_path, library, outbound_trap: OutboundTrap
):
    asked = (*_YEAR, "--duration", "75")
    env = outbound_trap.env()
    planned = make_film(tmp_path / "planned", library, *asked, effects=_CLOSE_UPS, env=env)
    assert not {unit.effect for unit in planned.plan.units} & {COLOUR, INSET}
    assert "could not be prepared" not in planned.result.output

    old = _CLOSE_UPS + _PLANNED_ALL_THE_SAME
    film = make_film(tmp_path / "old", library, *asked, effects=old, env=env)
    on_faces = [unit for unit in film.plan.units if unit.effect in {COLOUR, INSET}]
    assert on_faces
    assert film.result.output.count("could not be prepared") == len(on_faces)
    seen = _seen(film, on_faces)
    assert seen and not any(join.drawn for join in seen), seen
