"""One recorded outing, from the editor's cut to the maps and shots on the finished film."""

from __future__ import annotations

from dataclasses import replace
from functools import partial
from pathlib import Path

import numpy as np
import pytest

from immich_memories.analysis.dynamic.saved import read_dynamic_plan
from tests.e2e import fake_immich as service
from tests.features.cli_harness import film_facts
from tests.integration.features.film_slice import FilmSlice, make_film, slice_library
from tests.integration.features.hdr_films import (
    HDR_OUTPUT,
    HLG,
    STANDARD,
    assert_hdr,
    assert_standard,
)
from tests.integration.features.real_editor import generate
from tests.integration.features.recordings import CAPTIONED, RACE_DAY, race_files
from tests.integration.features.route_films import (
    _DAY,
    ONLY_A_MAP,
    RACE,
    _degrees_of_the_course,
    line_on,
    maps_of,
    recorded_by_the_owner,
    shots_of,
)
from tests.integration.features.route_maps_in_hdr import _originals, _pictures
from tests.integration.features.scripted_preparation import run_prepared

pytestmark = [
    pytest.mark.fake_immich_only("films a fake Immich of its own, with a recording"),
    pytest.mark.feature("tracks.route-map"),
]


def _middle(film: FilmSlice, shot: str) -> np.ndarray:
    return film.frame_at(film.begins(shot) + film.lasts(shot) / 2)


@pytest.mark.parametrize("seconds", [30, 60, 120])
@pytest.mark.parametrize("orientation", ["landscape", "portrait"])
@pytest.mark.parametrize("transfer", [STANDARD, HLG], ids=["sdr", "hlg"])
def test_one_map_keeps_every_shot_of_the_outing(
    tmp_path, fake_immich, outbound_trap, monkeypatch, seconds, orientation, transfer
):
    # WHY: the shared library has a photo much later in the day. Here the last race shot
    # closes the film, near the finish in the short ones and two thirds along in the longest.
    monkeypatch.setattr(service, "TIMELINE_ASSETS", ())
    race = {30: RACE[2:23:10], 60: RACE[6:23:2], 120: RACE[:17]}[seconds]
    pictures = _pictures(transfer, race) if transfer == HLG else race
    originals = _originals(tmp_path, pictures, HLG) if transfer == HLG else {}
    args = (*_DAY, "--duration", str(seconds), "--orientation", orientation)
    env = outbound_trap.env() | (HDR_OUTPUT if transfer == HLG else {})
    env["IMMICH_MEMORIES_TITLE_SCREENS__ENABLED"] = "false"
    env["IMMICH_MEMORIES_EFFECTS__LEVEL"] = "medium"
    with slice_library(tmp_path, fake_immich, more=pictures) as server, server.serving(originals):
        film = make_film(
            tmp_path, server, *args, effects=CAPTIONED + ONLY_A_MAP, env=env,
            prepare=recorded_by_the_owner(race_files()), strict=True,
        )  # fmt: skip
        env["IMMICH_MEMORIES_EFFECTS__LEVEL"] = "off"
        plain = generate(
            replace(film.home, extra_env=tuple(env.items())), *args, "--no-music", "--quiet",
            runner=partial(run_prepared, before=CAPTIONED),
        )  # fmt: skip

    assert read_dynamic_plan(Path(plain.plan["__attempt_dir__"])) is None
    assert shots_of(film) == [row["asset_id"] for row in plain.carriers]
    for path in (film.film, plain.film):
        facts = film_facts(path)
        assert (facts.height > facts.width) == (orientation == "portrait")
        assert facts.duration <= seconds + 0.6
        if transfer == HLG:
            assert_hdr(path, HLG)
        else:
            assert_standard(path)
    alone = replace(film, film=plain.film)
    for shot in shots_of(film):
        assert np.abs(_middle(film, shot) - _middle(alone, shot)).mean() < 5

    units = maps_of(film)
    assert {unit.options["day"] for unit in units} == {RACE_DAY}
    assert len({unit.options["seed"] for unit in units}) == 1
    assert all(film.shows(unit) for unit in units)
    assert not any(alone.shows(unit) for unit in units)
    if seconds == 120:
        assert len(units) > 1
        last = units[-1]
        assert last.beside[1] == shots_of(film)[-1]
        assert last.options["piece"]["until"] == last.options["ends"] is not None
        if transfer == STANDARD and orientation == "landscape":
            # The recorded course is a 270 degree arc. The last photo is at 180 degrees.
            ends = film.starts_at(last) + film.seconds_of(last)
            assert _degrees_of_the_course(line_on(film, ends - 1.7)) == pytest.approx(180, abs=5)
    else:
        assert units[-1].options.get("piece", {}).get("until") is None
