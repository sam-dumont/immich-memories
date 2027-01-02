"""Which videos of a cut are ramped, and at what speeds."""

from dataclasses import replace

import pytest

from immich_memories.analysis.clips.peak_action import Action
from immich_memories.analysis.clips.shot_actions import ShotPart
from immich_memories.analysis.clips.speech import resolve_speech_cuts
from immich_memories.analysis.dynamic.cut import CutShot, SettledCut, read_only
from immich_memories.analysis.dynamic.fit import fit_units
from immich_memories.analysis.dynamic.shot_effects import ShotEffects
from immich_memories.analysis.dynamic.speed_ramps import SpeedRamps, ramp_keys
from immich_memories.analysis.dynamic.step import DynamicStep
from immich_memories.processing.speed_ramp import fitted_keys
from immich_memories.speech.facts import SpeechMeasurementUnavailable
from tests.conftest import make_asset
from tests.test_dynamic_fit import cut_of, group
from tests.test_dynamic_plan import Maker


def _cut(*shots, action=lambda _: None, seed=5):
    return SettledCut(tuple(shots), 5.0, seed=seed, action=action)


def _video(name, seconds=5.0, **more):
    more.setdefault("facts", {"speech_regions": []})
    return CutShot(name, seconds, moving=True, **more)


def _acts(begins=0.8, peaks=3.0, ends=5.0, **strengths):
    """An action in each of these videos, all of them shown from the start."""

    def action(name):
        if name not in strengths:
            return None
        return ShotPart(make_asset(name), 0.0, ends), Action(begins, peaks, strengths[name])

    return action


def _film(*videos, photos=30):
    """The videos with this many photos of four seconds around each."""
    shots = []
    for number, video in enumerate(videos):
        shots += [CutShot(f"{number}-{n}", 4.0) for n in range(photos)] + [video]
    return [*shots, CutShot("last", 4.0)]


def _ramped(cut):
    return [offer.unit.key for offer in SpeedRamps().offers(cut)]


def test_a_clear_action_runs_up_fast_and_goes_by_slowly():
    [offer] = SpeedRamps().offers(_cut(*_film(_video("run")), action=_acts(run=3.0)))
    unit = offer.unit

    keys = unit.options["keys"]
    assert unit.effect == "speed-ramp"
    fastest = max(keys, key=lambda key: key[1])
    slowest = min(keys, key=lambda key: key[1])
    assert fastest[1] == pytest.approx(2.4, rel=0.09)
    assert slowest[1] == pytest.approx(0.38, rel=0.09)
    # Fast before the peak, slow from it.
    assert fastest[0] < 3.0
    assert slowest[0] == 3.0
    assert keys[0][1] == keys[-1][1] == 1.0
    assert [second for second, _ in keys] == sorted(second for second, _ in keys)


@pytest.mark.parametrize(
    "video",
    [
        _video("run", slot=("run", "other")),
        _video("run", overlap_after=0.5),
        CutShot("run", 5.0),
        _video("run", seconds=2.0),
    ],
    ids=["half a screen", "fades", "a photo", "too short"],
)
def test_a_video_that_must_not_change_speed_does_not(video):
    action = _acts(peaks=1.4, ends=video.seconds, run=3.0)
    assert _ramped(_cut(*_film(video), action=action)) == []


def test_the_film_neither_opens_nor_ends_on_one():
    shots = [_video("first"), CutShot("a", 4.0), _video("end")]

    assert _ramped(_cut(*shots, action=_acts(first=5.0, end=5.0))) == []


def test_the_clearest_action_weighs_most():
    shots = _film(_video("walks"), _video("runs"), photos=3)
    offers = SpeedRamps().offers(_cut(*shots, action=_acts(walks=2.1, runs=6.0)))

    assert {offer.unit.key: offer.weight for offer in offers} == {"walks": 2.1, "runs": 6.0}


def test_the_same_film_ramps_alike_and_another_seed_a_little_differently():
    shots = _film(_video("run"))
    one, same, other = (
        next(SpeedRamps().offers(_cut(*shots, action=_acts(run=3.0), seed=seed))).unit.options[
            "keys"
        ]
        for seed in (5, 5, 6)
    )

    assert one == same
    assert one != other


def test_any_moment_can_be_ramped_whoever_chose_it():
    keys = ramp_keys(24.0, 20.0, 25.0, seed=1)

    assert keys[1][0] == 20.8
    assert keys[-1][0] <= 25.0
    # Less of a run up where the clip starts later, and no ramp without room on both sides.
    assert ramp_keys(22.4, 20.0, 25.0, seed=1)[0][0] == 20.0
    assert ramp_keys(20.9, 20.0, 25.0, seed=1) is None
    assert ramp_keys(24.6, 20.0, 25.0, seed=1) is None


def test_slow_motion_can_take_more_screen_time_without_using_more_footage():
    cut = _cut(*_film(_video("run", seconds=2.5)), action=_acts(peaks=1.5, ends=2.5, run=3.0))
    [offer] = SpeedRamps().offers(cut)
    film = fit_units(cut, [offer.unit], beat_seconds=0.5)

    [ramp] = film.effects
    keys = ramp.unit.options["keys"]
    assert 0.0 <= keys[0][0] < keys[-1][0] <= 2.5
    assert min(keys, key=lambda key: key[1])[0] == 1.5
    assert keys[-2][0] == 2.05  # Room to grow keeps the full 0.55 s in slow motion.
    assert ramp.seconds > 2.5
    assert fitted_keys(keys, ramp.seconds, 0.0, 2.5, 30)
    assert not film.lengths


def test_a_requested_film_length_leaves_a_short_video_at_one_speed():
    cut = _cut(*_film(_video("run", seconds=2.2)), action=_acts(peaks=1.4, ends=2.2, run=3.0))
    assert _ramped(cut) == ["run"]
    assert _ramped(replace(cut, may_grow=0.0)) == []


def _fixed_cut(video):
    action = _acts(peaks=1.4, ends=video.seconds, run=3.0)
    return replace(_cut(*_film(video, photos=1), action=action), may_grow=0.0)


def test_a_short_shot_can_ramp_without_making_the_film_longer():
    cut = _fixed_cut(_video("run", seconds=2.5))
    offers = list(SpeedRamps().offers(cut))

    assert len(offers) == 1
    unit = offers[0].unit
    assert unit.effect == "speed-ramp"
    assert unit.seconds <= 2.5
    keys = unit.options["keys"]
    assert [second for second, _ in keys] == [0.3, 0.5, 0.75, 1.15, 1.4, 1.8, 2.05]
    assert fitted_keys(keys, unit.seconds, 0.0, 2.5, 30)
    film = fit_units(cut, [unit], beat_seconds=0.5)
    assert [row.shots for row in film.sequence] == [(shot.asset_id,) for shot in cut.shots]
    assert not film.lengths
    assert film.extra == 0.0


def test_a_four_second_shot_keeps_the_full_ramp():
    [offer] = SpeedRamps().offers(_fixed_cut(_video("run", seconds=4.0)))

    assert offer.unit.options["keys"] == [
        [0.0, 1.0],
        [0.2, 1.0],
        [0.45, 2.219],
        [1.15, 2.219],
        [1.4, 0.377],
        [1.95, 0.377],
        [2.2, 1.0],
    ]


def test_even_speech_before_the_run_up_rules_out_a_short_ramp():
    video = _video("run", seconds=2.5, facts={"speech_regions": [(0.0, 0.1)]})
    assert _ramped(_fixed_cut(video)) == []


def test_a_two_second_shot_stays_whole_at_normal_speed():
    cut = _fixed_cut(_video("run", seconds=2.0))
    units = [offer.unit for offer in SpeedRamps().offers(cut)]
    assert not units
    film = fit_units(cut, units, beat_seconds=0.5)
    assert film.sequence[1].shots == ("run",)
    assert film.sequence[1].seconds == 2.0
    assert not film.effects


@pytest.mark.parametrize("seconds", [2.5, 5.0])
def test_slow_motion_does_not_take_over_a_sentence(seconds):
    video = _video("run", seconds=seconds, facts={"speech_regions": [(1.0, 1.8)]})
    assert _ramped(_cut(*_film(video), action=_acts(peaks=1.5, ends=seconds, run=3.0))) == []


def test_only_the_clip_measured_as_silent_can_change_speed():
    def regions_for(name):
        if name == "unknown":
            raise SpeechMeasurementUnavailable("audio unavailable")
        return [] if name == "quiet" else [(1.0, 1.8)]

    carriers = [
        {"asset_id": name, "kind": "video", "seconds": 5.0, "raw_seconds": 5.0}
        for name in ("unknown", "quiet", "speaking")
    ]
    rows = resolve_speech_cuts(carriers, regions_for, buffer=0.08)
    shots = _film(*(_video(row["asset_id"], facts=read_only(row)) for row in rows))
    cut = _cut(*shots, action=_acts(unknown=3.0, quiet=3.0, speaking=3.0))

    assert _ramped(cut) == ["quiet"]


def test_a_null_speech_reading_cannot_clear_a_clip_for_a_ramp():
    video = _video("run", facts={"speech_regions": None})
    assert _ramped(_cut(*_film(video), action=_acts(run=3.0))) == []


@pytest.mark.parametrize(("seconds", "peaks", "count"), [(2.2, 1.4, 1), (2.5, 1.5, 2)])
def test_two_slow_shots_share_the_films_remaining_time(seconds, peaks, count):
    shots = _film(_video("run", seconds=seconds), _video("jump", seconds=seconds))
    cut = _cut(*shots, action=_acts(peaks=peaks, ends=seconds, run=3.0, jump=4.0))
    offers = list(SpeedRamps().offers(cut))
    assert len(offers) == 2

    allowance = max(o.unit.seconds - seconds for o in offers)
    limited = replace(cut, may_grow=allowance)
    units = [o.unit for o in SpeedRamps().offers(limited)]
    film = fit_units(limited, units, beat_seconds=0.5)

    assert len(film.effects) == count
    assert film.effects[0].seconds > seconds
    if count == 2:
        assert film.effects[1].seconds <= seconds
    assert film.extra <= allowance
    assert not film.lengths


def test_a_fast_run_up_can_still_use_more_footage_than_its_screen_time():
    cut = _cut(*_film(_video("run", seconds=4.0)), action=_acts(peaks=4.0, run=3.0))
    [offer] = SpeedRamps().offers(cut)
    assert offer.unit.seconds <= 4.0
    assert offer.unit.options["keys"][-1][0] == 4.8


def test_a_sentence_elsewhere_in_the_clip_stays_out_of_the_ramp():
    video = _video("run", seconds=2.5, facts={"speech_regions": [(3.5, 6.0)]})
    cut = _cut(*_film(video), action=_acts(peaks=1.5, ends=2.5, run=3.0))
    assert _ramped(cut) == ["run"]


def test_a_ramp_does_not_shorten_photos_when_a_group_used_the_spare_time():
    cut = cut_of(p2={"moving": True, "seconds": 2.2, "facts": {"speech_regions": []}})
    cut = replace(cut, action=_acts(peaks=1.4, ends=2.2, p2=3.0))
    wall = Maker(group("p5", "p6", least=24, comfortable=24))
    ramps = ShotEffects((SpeedRamps(),))

    before = DynamicStep(7, (wall,)).plan(cut)
    assert len(before.units) == 1
    holds = [before.lengths.get(shot.asset_id, shot.seconds) for shot in cut.shots]
    assert sum(holds) == pytest.approx(cut.seconds)
    assert DynamicStep(7, (ramps,)).plan(cut).units
    assert DynamicStep(7, (wall, ramps)).plan(cut) == before
