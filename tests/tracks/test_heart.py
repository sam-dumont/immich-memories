"""Heart rate, from the file to the store: a heart's, and to the worker that draws the map."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import timedelta

import numpy as np
import pytest

from immich_memories.tracks.kept_lines import packed, unpacked
from immich_memories.tracks.line import Zones
from immich_memories.tracks.reading import _fit_power, _zones, read_track
from immich_memories.tracks.routes import FilmRoutes, Role
from immich_memories.tracks.sent_routes import received_routes, sent_routes
from tests.tracks.synthetic import Fix, fit, gpx, ride, tcx
from tests.tracks.test_sent_routes import FIRST, _day


def beating(rate, *, hours=1 / 3) -> list[Fix]:
    """Positions a second apart, with the beats `rate` gives for each second."""
    return [replace(fix, bpm=round(rate(n))) for n, fix in enumerate(ride(hours=hours, every=1))]


def waving(second: int) -> float:
    return 140 + 20 * np.sin(second / 90)


def hearts(payload: bytes):
    [recording] = read_track(payload)[1]
    return recording.line.hearts


@pytest.mark.parametrize("write", [fit, tcx, gpx])
def test_every_format_gives_its_heart_rate_point_by_point(write):
    assert hearts(write(beating(waving)))[[0, 141, 424]].tolist() == [140, 160, 120]


@pytest.mark.parametrize(
    "rate",
    [
        lambda _: 151,
        lambda n: waving(n) + (45 if n // 100 % 3 == 1 else 0),
        lambda n: 0 if n % 4 == 0 else waving(n),
    ],
    ids=["stuck", "leaps to the steps and back", "drops out"],
)
def test_what_is_no_heart_is_not_told(rate):
    assert np.isnan(hearts(fit(beating(rate)))).all()


def test_one_slip_costs_only_itself():
    slipped = hearts(fit(beating(lambda n: 0 if n == 500 else waving(n))))

    assert np.isnan(slipped[500]) and np.isfinite(slipped).sum() == len(slipped) - 1


def test_it_is_kept_with_the_line_and_is_in_no_repr():
    [recording] = read_track(fit(beating(waving)))[1]

    [again] = unpacked(packed([recording]))

    assert np.array_equal(again.line.hearts, recording.line.hearts)
    assert "hearts" not in repr(recording.line)


def test_a_render_worker_gets_what_a_body_did_for_the_same_map():
    day = _day(FIRST)
    [piece] = day.pieces
    values = np.array([101.0, np.nan, 103.0, 104.0])
    zones = Zones("hearts", (10.0, 20.0, 30.0))
    line = replace(piece.line, powers=values, hearts=values + 50, zones=zones)
    routes = FilmRoutes(Role.HIGHLIGHTS, (replace(day, pieces=(replace(piece, line=line),)),))

    sent = json.loads(json.dumps(sent_routes(routes, lambda _day: True), allow_nan=False))
    drawn = received_routes(sent).days[0].pieces[0].line

    np.testing.assert_array_equal(drawn.powers, line.powers)
    np.testing.assert_array_equal(drawn.hearts, line.hearts)
    assert drawn.zones == zones


def test_a_route_without_them_or_from_an_older_app_is_still_drawn():
    sent = sent_routes(FilmRoutes(Role.HIGHLIGHTS, (_day(FIRST),)), lambda _day: True)
    [piece] = sent["days"][0]["pieces"]
    assert not {"powers", "hearts", "zones"} & set(piece)
    line = received_routes(json.loads(json.dumps(sent))).days[0].pieces[0].line
    assert np.isnan(line.powers).all() and np.isnan(line.hearts).all() and line.zones is None


class _Field:
    def __init__(self, name, value, units):
        self.name, self.value, self.units = name, value, units


class _Frame:
    """A record of a foot pod, which writes several values in watts under names of its own."""

    def __init__(self, *fields):
        self.fields = [_Field(*each) for each in fields]

    def get_value(self, name, fallback=None):
        return next((f.value for f in self.fields if f.name == name), fallback)


@pytest.mark.parametrize(
    ("fields", "watts"),
    [
        ([("Form Power", 70, "Watts"), ("Power", 251, "Watts")], 251),
        ([("Running_Power", 251, "watts"), ("Air Power", 4, "watts")], 251),
        ([("power", 240, "watts"), ("Power", 251, "Watts")], 240),
        ([("Form Power", 70, "Watts")], None),
        ([("Power", 3, "score")], None),
    ],
)
def test_the_power_of_a_run_is_known_by_what_it_is_and_not_by_who_wrote_it(fields, watts):
    assert _fit_power(_Frame(*fields)) == watts


class _Counted(_Frame):
    def __init__(self, name, *fields):
        super().__init__(*fields)
        self.name = name


@pytest.mark.parametrize(
    ("frame", "found"),
    [
        (_Counted("session", ("time_in_hr_zone", (60, 300, 90), "s")), [("hearts", (60, 300, 90))]),
        (
            _Counted(
                "time_in_zone",
                ("reference_mesg", "session", None),
                ("time_in_hr_zone", (60, 300, None), "s"),
                ("time_in_power_zone", (10, 20, 30), "s"),
            ),
            [("powers", (10, 20, 30)), ("hearts", (60, 300, 0))],
        ),
        (
            _Counted(
                "time_in_zone", ("reference_mesg", "split", None), ("time_in_hr_zone", (6, 3), "s")
            ),
            [],
        ),
        (_Counted("session", ("time_in_hr_zone", (0, 300, 0), "s")), []),
        (_Counted("session"), []),
    ],
    ids=["session", "both", "of a split", "all in one", "none"],
)
def test_zones_are_those_the_device_counted_for_the_whole_outing(frame, found):
    assert [tuple(each) for each in _zones(frame)] == found


def test_zones_stay_with_the_whole_line_and_on_this_machine():
    [recording] = read_track(fit(beating(waving)))[1]
    line = replace(recording.line, zones=Zones("hearts", (60.0, 300.0)))

    [again] = unpacked(packed([replace(recording, line=line)]))

    assert again.line.zones == line.zones
    assert "300" not in repr(line)
    assert line.shifted(5).zones == line.zones
    assert line.between(line.start, line.end).zones == line.zones
    assert line.part(slice(0, 20)).zones is None


def test_a_long_pause_is_not_a_stuck_heart_sensor():
    fixes = beating(waving)
    paused = [
        replace(fix, time=fix.time + timedelta(minutes=35)) if i >= 500 else fix
        for i, fix in enumerate(fixes)
    ]
    np.testing.assert_array_equal(hearts(fit(paused)), hearts(fit(fixes)))
