"""The film holds one photo while the others of its moment change in a small window."""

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
    frame_at,
    hdr_library,
)
from tests.integration.features.real_editor import generate, home_on
from tests.integration.features.scripted_preparation import run_prepared
from tests.integration.features.test_groups_beside_others import _STANDS

pytestmark = [
    pytest.mark.fake_immich_only("films a fake Immich of its own"),
    pytest.mark.feature("photos.groups"),
]


@pytest.mark.parametrize("orientation", ["portrait", "landscape"])
@pytest.mark.parametrize("transfer", [STANDARD, HLG], ids=["sdr", "hlg"])
def test_one_window_flips_through_the_photos_of_a_moment(
    tmp_path, fake_immich, outbound_trap, orientation, transfer
):
    args = (*_FILM, "--orientation", orientation, "--transition", "cut")
    env = outbound_trap.env() | {"IMMICH_MEMORIES_EFFECTS__LEVEL": "medium"}
    if transfer == HLG:
        library = hdr_library(tmp_path, fake_immich, with_video=True)
        env |= HDR_OUTPUT
    else:
        library = slice_library(tmp_path, fake_immich)
    effects = _only("inset_burst")
    if orientation == "landscape":
        # WHY: in the wide fixture a run of days takes the group's time. Give it
        # to the starred photo with three other pictures of its own moment.
        effects += """
from immich_memories.analysis.dynamic import step
step._MAKERS = (step.many_pictures,)
"""
        effects += _STANDS.format(
            where="place.empty and place.starred and sum(e.purpose == 'moment' and "
            "e.beside == cut.shots[place.shot].asset_id for e in place.extras) >= 3"
        )
    with library as server:
        made = make_film(tmp_path / "on", server, *args, effects=effects, env=env)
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
    extras = {row["asset_id"]: row for row in made.cut["group_material"]["extras"]}
    bursts = [unit for unit in _groups(made) if unit.effect == "inset_burst"]
    assert bursts
    for unit in bursts:
        assert all(
            extras[key]["purpose"] == "moment" and extras[key]["beside"] == unit.key
            for key in unit.extra
        )
        starts, ends = _span(made, unit)
        beat = (ends - starts) / unit.beats
        rows = [row for row in unit.pictures[1:] if not row.options.get(SPARE)]
        assert 3 <= len(rows) <= 6
        frames = []
        for row in rows:
            at = row.enters + 0.8
            frames.append(frame_at(made.film, starts + beat * at))
            if transfer == STANDARD:
                assert {unit.key, row.asset_id} <= made.pictures_at(unit, at)
        changed = np.ptp(frames, axis=0).max(axis=-1) > 40
        assert 0.04 < changed.mean() < 0.4
