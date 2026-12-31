"""The soft ground of a group in a finished PQ film, made of a photo lighter than white."""

from __future__ import annotations

import numpy as np
import pytest

from immich_memories.analysis.dynamic.many_pictures import OPENS
from immich_memories.analysis.dynamic.saved import DYNAMIC_PLAN_FILE, read_dynamic_plan
from immich_memories.processing.group_grids import MOSAIC
from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.film_slice import LENGTH_IS_THE_APPS, make_film
from tests.integration.features.group_films import _FILM, _full_screen, _groups, _only, _span
from tests.integration.features.hdr_effects import _settled
from tests.integration.features.hdr_films import (
    BRIGHT,
    HDR_OUTPUT,
    KIND,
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
from tests.integration.features.real_editor import home_on, library_with_held, run
from tests.integration.features.scripted_preparation import _SCRIPTED_PREPARATION

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")


@pytest.mark.feature("hdr.effects")
def test_the_ground_of_a_group_keeps_the_colour_of_a_photo_in_the_sun(
    tmp_path,
    fake_immich: FakeImmichServer,
    outbound_trap: OutboundTrap,
    monkeypatch: pytest.MonkeyPatch,
):
    """Sand whose red is lighter than white. Cut off channel by channel, it turns 10 to 20 degrees
    to green."""
    # The ground comes from the full-screen photo. Ask the planner which photo
    # that is before giving it sunlight, leaving the other tiles in their own colours.
    args = (*_FILM, "--orientation", "portrait")
    env = outbound_trap.env() | HDR_OUTPUT
    effects = _only(MOSAIC)
    with library_with_held(tmp_path / "immich", fake_immich) as server:
        home = home_on(tmp_path / "plan", server, env | {"IMMICH_MEMORIES_EFFECTS__LEVEL": "auto"})
        result = run(
            home, "generate", *args, "--no-render", "--no-music", "--quiet",
            child=LENGTH_IS_THE_APPS + effects + _SCRIPTED_PREPARATION,
        )  # fmt: skip
    assert result.returncode == 0, result.explain()
    [saved] = home.root.rglob(DYNAMIC_PLAN_FILE)
    plan = read_dynamic_plan(saved.parent)
    assert plan is not None
    for group in plan.units:
        if group.effect == MOSAIC:
            for key in _full_screen(group).values():
                monkeypatch.setitem(KIND, key, (BRIGHT, True))
    sand = (250, 205, 150)
    with hdr_library(tmp_path / "library", fake_immich, sunny=sand) as server:
        made = make_film(tmp_path, server, *args, effects=effects, env=env)

    assert_hdr(made.film, PQ)
    # Different cuts can use a different picture for the ground. Follow the bright sample.
    [lead, *_] = [
        (unit, when)
        for unit in _groups(made)
        for when, key in _full_screen(unit).items()
        if KIND[key][0] == BRIGHT
    ]
    unit, when = lead
    starts, ends = _span(made, unit)
    alone = starts + 1.0 if when == OPENS else ends - 1.0
    photo = colour_of(frame_at(made.film, alone))
    ground = ground_of(whole_frame_at(made.film, _settled(made, unit)))
    print("in the sun", photo, ground, hue_of(photo), hue_of(ground))
    assert light_of(np.array(photo), PQ) > 1
    assert abs(hue_of(ground) - hue_of(photo)) <= 5, (photo, ground)
