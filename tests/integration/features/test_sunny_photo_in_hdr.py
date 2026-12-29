"""The soft ground of a group in a finished PQ film, made of a photo lighter than white."""

from __future__ import annotations

import numpy as np
import pytest

from immich_memories.analysis.dynamic.many_pictures import OPENS
from immich_memories.processing.group_grids import MOSAIC
from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.film_slice import make_film
from tests.integration.features.group_films import _FILM, _full_screen, _groups, _only, _span
from tests.integration.features.hdr_effects import _settled
from tests.integration.features.hdr_films import (
    HDR_OUTPUT,
    LEAD,
    PQ,
    assert_hdr,
    colour_of,
    frame_at,
    ground_of,
    hdr_library,
    hue_of,
    light_of,
    whole_frame_at,
)

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")


@pytest.mark.feature("hdr.effects")
def test_the_ground_of_a_group_keeps_the_colour_of_a_photo_in_the_sun(
    tmp_path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap
):
    """Sand whose red is lighter than white. Cut off channel by channel, it turns 10 to 20 degrees
    to green."""
    sand = ((250, 205, 150), True)
    with hdr_library(tmp_path / "library", fake_immich, lead=sand) as server:
        made = make_film(
            tmp_path, server, *_FILM, "--orientation", "portrait", effects=_only(MOSAIC),
            env=outbound_trap.env() | HDR_OUTPUT,
        )  # fmt: skip

    assert_hdr(made.film, PQ)
    [unit, *_] = [unit for unit in _groups(made) if LEAD in _full_screen(unit).values()]
    starts, ends = _span(made, unit)
    alone = starts + 1.0 if _full_screen(unit).get(OPENS) == LEAD else ends - 1.0
    photo = colour_of(frame_at(made.film, alone))
    ground = ground_of(whole_frame_at(made.film, _settled(made, unit)))
    print("in the sun", photo, ground, hue_of(photo), hue_of(ground))
    assert light_of(np.array(photo), PQ) > 1
    assert abs(hue_of(ground) - hue_of(photo)) <= 5, (photo, ground)
