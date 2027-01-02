"""The first frame of a playing Live Photo gets a moment of its own."""

from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from immich_memories import generate_dynamic
from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.cut import CutShot, SettledCut
from immich_memories.analysis.dynamic.fit import fit_units
from immich_memories.analysis.dynamic.shot_effects import shot_effects
from immich_memories.analysis.dynamic.step import DynamicStep
from immich_memories.analysis.dynamic.units import SHOT, Picture, Unit
from immich_memories.audio.song_loop import decode_stereo
from immich_memories.config.loader import Config
from immich_memories.generate import GenerationParams
from immich_memories.generate_dynamic import Studio, UnitToDraw
from immich_memories.processing.assembly_config import (
    AssemblyClip,
    AssemblySettings,
    standalone_assembly_encoding_plan,
)
from tests.integration.features.hdr_films import (
    HLG,
    STANDARD,
    assert_hdr,
    assert_standard,
    frames_of,
    live_clip,
)
from tests.test_dynamic_fit import join
from tests.test_dynamic_plan import Maker
from tests.test_speed_ramps import _acts, _video

_LIVE = CutShot(
    "live", 3.0, moving=True, can_stand=True, facts={"live_material": {"pieces": ["motion"]}}
)
_FILM = FilmContext(Path("."), "day", ())


def _cut(*shots):
    return SettledCut((CutShot("first", 9.0), *shots, CutShot("last", 9.0)), 5.0)


def _plan(cut, *, room=2.0, seed=3):
    return DynamicStep(seed, (shot_effects(_FILM),), may_grow=room).plan(cut)


def test_the_film_grows_by_the_hold_and_plays_every_shot_whole():
    cut = _cut(_LIVE)
    plan = _plan(cut)
    [unit] = plan.units
    assert unit.effect == "live_hold" and unit.chosen == ("live",)
    hold = unit.seconds - _LIVE.seconds
    assert 1.0 <= hold <= 1.4
    film = fit_units(cut, plan.units, plan.beat_seconds)
    assert film.extra == pytest.approx(hold)
    assert not film.lengths
    assert [row.seconds for row in film.sequence] == [9.0, unit.seconds, 9.0]
    assert _plan(cut) == plan
    assert _plan(cut, seed=4).units[0].seconds != unit.seconds


@pytest.mark.parametrize(
    ("shot", "room"),
    [
        (_LIVE, 0.0),
        (_LIVE, 0.9),
        (replace(_LIVE, can_stand=False), 2.0),
        (CutShot("video", 3.0, moving=True), 2.0),
        (replace(_LIVE, slot=("live", "other")), 2.0),
        (replace(_LIVE, overlap_after=0.4), 2.0),
        (replace(_LIVE, facts={}), 2.0),
    ],
    ids=["asked", "too little time", "speech", "video", "shared", "fade", "missing motion"],
)
def test_a_hold_needs_time_and_a_live_photo_that_can_stand(shot, room):
    assert not _plan(_cut(shot), room=room).units


@pytest.mark.parametrize("changed", [replace(_LIVE, can_stand=False), replace(_LIVE, seconds=2.5)])
def test_a_saved_hold_cannot_stretch_a_changed_shot(changed):
    plan = _plan(_cut(_LIVE))
    film = fit_units(_cut(changed), plan.units, plan.beat_seconds)
    assert not film.effects
    assert film.sequence[1].seconds == changed.seconds


@pytest.mark.parametrize("gap", [1, 16])
def test_a_star_wins_when_the_film_can_show_only_one_hold(gap):
    shots = [CutShot(f"shot-{n}", 4.0) for n in range(gap)]
    cut = _cut(_LIVE, *shots, replace(_LIVE, asset_id="star", favourite=True))
    for seed in range(10):
        [unit] = _plan(cut, room=4.0, seed=seed).units
        assert unit.key == "star"


def test_the_opening_and_ending_play_right_away():
    cut = SettledCut((_LIVE, CutShot("middle", 16.0), replace(_LIVE, asset_id="end")), 5.0)
    assert not _plan(cut).units


@pytest.mark.parametrize(("gap", "count"), [(5, 1), (16, 2)])
def test_holds_stay_a_minute_apart_even_with_another_effect_between(gap, count):
    shots = [CutShot(f"shot-{n}", 4.0) for n in range(gap)]
    cut = _cut(_LIVE, *shots, replace(_LIVE, asset_id="later"))
    step = DynamicStep(2, (Maker(join("shot-2", "shot-3")), shot_effects(_FILM)))
    assert sum(unit.effect == "live_hold" for unit in step.plan(cut).units) == count


def test_a_hold_and_slow_motion_cannot_both_spend_the_same_second():
    cut = _cut(_LIVE, CutShot("plain", 4.0), _video("run", seconds=2.2))
    cut = replace(cut, action=_acts(peaks=1.4, ends=2.2, run=3.0))
    both = _plan(cut, room=2.0)
    assert {unit.effect for unit in both.units} == {"speed-ramp", "live_hold"}
    short = _plan(cut, room=1.0)
    assert len(short.units) == 1
    assert not short.lengths


@pytest.mark.parametrize("transfer", [STANDARD, HLG])
def test_the_hold_starts_at_the_chosen_frame_and_delays_the_sound(tmp_path, transfer):
    source = tmp_path / "live.mp4"
    live_clip(source, transfer)
    clip = AssemblyClip(source, duration=2.0, asset_id="live", input_seek=0.5)
    unit = Unit(SHOT, (Picture("live"),), effect="live_hold", seconds=3.2, options={"hold": 1.2})
    params = GenerationParams(clips=[], output_path=tmp_path / "film.mp4", config=Config())
    studio = Studio(params, AssemblySettings(standalone_assembly_encoding_plan()), tmp_path, {})
    draw = generate_dynamic._DRAWERS["live_hold"]

    drawn = draw(UnitToDraw(unit, 3.2, (None,), None), [clip], studio)

    assert drawn.duration == 3.2 and drawn.input_seek == 0
    if transfer == HLG:
        assert_hdr(drawn.path, HLG)
    else:
        assert_standard(drawn.path)
    chosen = frames_of(source)[15:75]
    frames = frames_of(drawn.path)
    assert len(frames) == 96
    assert np.all(frames[:36] == chosen[0])
    assert np.array_equal(frames[36:], chosen)
    sound = decode_stereo(drawn.path)
    assert len(sound) / 48000 == pytest.approx(len(frames) / 30, abs=0.03)
    assert np.max(np.abs(sound[: 48000 * 11 // 10])) < 0.001
    assert np.std(sound[48000 * 12 // 10 :]) > 0.001
