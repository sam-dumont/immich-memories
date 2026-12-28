"""Where the film's own joins go: on the beat of its song, and not over a face that fills the photo."""

from __future__ import annotations

import pytest

from immich_memories.processing.drawn_joins import COLOUR, INSET
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.film_slice import click_track, make_film
from tests.integration.features.join_films import (
    _CLOSE_UPS,
    _EVERYWHERE,
    _NOWHERE,
    _PLANNED_ALL_THE_SAME,
    _YEAR,
    TURNS,
    _seen,
)

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")


@pytest.mark.feature("render.shared-joins")
def test_a_join_turns_on_the_beat_of_the_song_and_takes_no_time(
    tmp_path, library, outbound_trap: OutboundTrap
):
    song = tmp_path / "song.wav"
    beats = click_track(song, 100)
    asked = (*_YEAR, "--duration", "75")
    plain, joined = (
        make_film(
            tmp_path / name, library, *asked, effects=effects, music=song, env=outbound_trap.env()
        )
        for name, effects in (("plain", _NOWHERE), ("joined", _EVERYWHERE))
    )

    turns = [join.turns_at for join in _seen(joined, joined.plan.units) if join.effect in TURNS]
    on = [min(abs(turn - beat) for beat in beats) <= 0.08 for turn in turns]
    assert turns and sum(on) >= 0.7 * len(on), turns
    assert abs(plain.seconds - joined.seconds) < 0.05
    # The same places without the joins cut straight, so what the other tests see is the join's.
    cuts = _seen(plain, joined.plan.units)
    assert cuts and not any(join.drawn for join in cuts), cuts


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
