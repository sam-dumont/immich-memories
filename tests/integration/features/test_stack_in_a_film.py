"""Prints over the film's photo, one per beat, in a finished film."""

from dataclasses import replace
from functools import partial
from pathlib import Path

import numpy as np
import pytest

from immich_memories.analysis.dynamic.group_places import SPARE
from immich_memories.analysis.dynamic.saved import read_dynamic_plan
from tests.integration.features.film_slice import LENGTH_IS_THE_APPS, make_film, slice_library
from tests.integration.features.group_films import _FILM, _groups, _only, _span
from tests.integration.features.hdr_films import (
    HDR_OUTPUT,
    HLG,
    STANDARD,
    assert_hdr,
    assert_standard,
    colour_of,
    frame_at,
    hdr_library,
)
from tests.integration.features.real_editor import generate, home_on
from tests.integration.features.scripted_preparation import run_prepared

pytestmark = [
    pytest.mark.fake_immich_only("films a fake Immich of its own"),
    pytest.mark.feature("photos.groups"),
]


@pytest.mark.parametrize("orientation", ["portrait", "landscape"])
@pytest.mark.parametrize("transfer", [STANDARD, HLG], ids=["sdr", "hlg"])
def test_the_stack_plays_one_print_a_beat_then_the_film_photo(
    tmp_path, fake_immich, outbound_trap, orientation, transfer
):
    args = (*_FILM, "--orientation", orientation, "--transition", "cut")
    env = outbound_trap.env()
    if transfer == HLG:
        library = hdr_library(tmp_path, fake_immich, with_video=True)
        env |= HDR_OUTPUT
    else:
        library = slice_library(tmp_path, fake_immich)
    with library as server:
        made = make_film(tmp_path / "on", server, *args, effects=_only("stack"), env=env)
        if transfer == STANDARD and orientation == "portrait":
            home = home_on(
                tmp_path / "off", server, env | {"IMMICH_MEMORIES_EFFECTS__LEVEL": "off"}
            )
            runner = partial(run_prepared, before=LENGTH_IS_THE_APPS)
            plain = generate(home, *args, "--no-music", "--quiet", runner=runner)
            assert read_dynamic_plan(Path(plain.plan["__attempt_dir__"])) is None
            assert [r["asset_id"] for r in plain.carriers] == [
                r["asset_id"] for r in made.cut["carriers"]
            ]
            assert not any(replace(made, film=plain.film).shows(unit) for unit in _groups(made))

    if transfer == HLG:
        assert_hdr(made.film, HLG)
    else:
        assert_standard(made.film)
    for unit in _groups(made):
        assert unit.effect == "stack"
        starts, ends = _span(made, unit)
        beat = (ends - starts) / unit.beats
        rows = [row for row in unit.pictures if not row.options.get(SPARE)]
        assert 5 <= len(rows) <= 7
        middle = []
        for n, row in enumerate([*rows[1:], rows[0]]):
            at = n + 0.5
            middle.append(colour_of(frame_at(made.film, starts + beat * at)))
            if transfer == STANDARD:
                assert row.asset_id in made.pictures_at(unit, at)
        assert np.ptp(middle, axis=0).max() > 40
        alone = colour_of(frame_at(made.film, ends - 1.5 * beat))
        assert alone == pytest.approx(middle[-1], abs=8)
