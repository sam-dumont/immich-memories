"""Which videos of a cut are ramped, and at what speeds."""

import pytest

from immich_memories.analysis.clips.peak_action import Action
from immich_memories.analysis.clips.shot_actions import ShotPart
from immich_memories.analysis.dynamic.cut import CutShot, SettledCut
from immich_memories.analysis.dynamic.speed_ramps import SpeedRamps, ramp_keys
from tests.conftest import make_asset


def _cut(*shots, action=lambda _: None, seed=5):
    return SettledCut(tuple(shots), 5.0, seed=seed, action=action)


def _video(name, seconds=5.0, **more):
    return CutShot(name, seconds, moving=True, **more)


def _acts(begins=0.8, peaks=3.0, **strengths):
    """An action in each of these videos, all of them shown from their first second to the sixth."""

    def action(name):
        if name not in strengths:
            return None
        return ShotPart(make_asset(name), 0.0, 5.0), Action(begins, peaks, strengths[name])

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
    assert _ramped(_cut(*_film(video), action=_acts(run=3.0))) == []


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
