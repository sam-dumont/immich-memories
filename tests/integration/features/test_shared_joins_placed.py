"""Where the film's own joins go: on the beat of its song."""

from __future__ import annotations

import pytest

from tests.features.cli_harness import OutboundTrap
from tests.integration.features.film_slice import click_track, make_film
from tests.integration.features.join_films import (
    _EVERYWHERE,
    _NOWHERE,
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
