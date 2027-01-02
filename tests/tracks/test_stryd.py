"""One power source for each run, even when both a watch and a foot pod write watts."""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from immich_memories.tracks.line import Zones
from immich_memories.tracks.power import mean_power
from immich_memories.tracks.reading import read_track
from tests.tracks.synthetic import FitSensor, fit, ride

_RUN = [replace(f, watts=300) for f in ride(hours=20 / 3600, kmh=12, every=1)]
_FORM = FitSensor("Form Power", "Watts", [62] * len(_RUN))
_LEG = FitSensor("Leg Spring Stiffness", "kN/m", [11] * len(_RUN))
_POD_MARK = FitSensor("Stryd Humidity", "%", [65] * len(_RUN))
_POD = FitSensor("Power", "Watts", [220] * 10 + [240] * 11)


def test_running_power_comes_from_the_pod_without_the_watch_average_or_power_zones():
    payload = fit(_RUN, sport=1, sensors=(_FORM, _POD, _LEG), watts=300, zones=True)
    [run] = read_track(payload)[1]

    assert mean_power(run.line) == pytest.approx(230)
    assert run.line.powers.tolist() == _POD.values
    assert run.totals.watts is None
    assert run.line.zones == Zones("hearts", (6, 14))


def test_a_short_sensor_silence_stays_silent_instead_of_switching_to_watch_watts():
    pod = replace(_POD, values=[220, None, 0] + [220] * 18)
    [run] = read_track(fit(_RUN, sport=1, sensors=(_POD_MARK, pod), watts=300))[1]

    assert np.isnan(run.line.powers[1])
    assert run.line.powers[2] == 0
    assert mean_power(run.line) == pytest.approx(220 * 18 / 19)


@pytest.mark.parametrize("bad", [None, 0, 1300, 5000])
def test_an_unreliable_pod_leaves_the_watch_average_and_zones_intact(bad):
    pod = replace(_POD, values=[bad] * len(_RUN))
    [run] = read_track(fit(_RUN, sport=1, sensors=(_FORM, pod, _LEG), watts=304, zones=True))[1]

    assert mean_power(run.line) == pytest.approx(304)
    assert run.line.zones == Zones("powers", (11, 9))


def test_a_patchy_pod_does_not_fill_in_a_missing_watch_sample():
    watch = [replace(_RUN[0], watts=None), *_RUN[1:]]
    pod = replace(_POD, values=[220] * 10 + [None] * 11)
    [run] = read_track(fit(watch, sport=1, sensors=(_FORM, pod, _LEG), watts=300))[1]

    assert np.isnan(run.line.powers[0])
    assert mean_power(run.line) == pytest.approx(300)


@pytest.mark.parametrize(
    ("sport", "sensors"),
    [
        (2, (_FORM, _POD, _LEG)),
        (1, (_POD, _FORM)),
        (1, (_FORM, _LEG, replace(_POD, units="score"))),
        (1, (_FORM, _LEG, replace(_POD, index=1))),
        (1, (_FORM, _LEG, replace(_POD, name="Air Power"))),
    ],
    ids=["ride", "unnamed app", "wrong units", "another app", "component"],
)
def test_the_watch_still_supplies_power_elsewhere(sport, sensors):
    [recording] = read_track(fit(_RUN, sport=sport, sensors=sensors, watts=300))[1]

    assert mean_power(recording.line) == pytest.approx(300)


def test_a_second_fix_at_the_same_instant_does_not_change_the_first_one():
    watch = [_RUN[0], replace(_RUN[0], watts=None), *_RUN[1:]]
    pod = replace(_POD, values=[220] * 11 + [None] * 11)
    marker = replace(_POD_MARK, values=[65] * len(watch))
    [run] = read_track(fit(watch, sport=1, sensors=(marker, pod), watts=300))[1]

    assert len(run.line) == len(_RUN)
    assert run.line.powers[0] == 300


def test_a_silent_watch_does_not_hide_the_pod_or_its_zeroes():
    watch = [replace(f, watts=None) for f in _RUN]
    pod = FitSensor("Stryd Power", "W", [0] + [220] * 20, index=2)
    [run] = read_track(fit(watch, sport=1, sensors=(pod,), watts=0))[1]

    assert run.line.powers.tolist() == pod.values
    assert mean_power(run.line) == pytest.approx(209)
