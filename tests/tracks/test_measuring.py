"""The length of a way: the device's own total first, a careful one without it, else none."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import numpy as np
import pytest

from immich_memories.tracks.files import spans_of
from immich_memories.tracks.kept_lines import packed, unpacked
from immich_memories.tracks.line import Line
from immich_memories.tracks.measuring import Source, together, way_of
from immich_memories.tracks.reading import read_track
from tests.tracks.synthetic import LAT, LON, METRES_PER_DEGREE, START, Fix, fit, gpx, ride, tcx


def walk(km=10.0, *, speed=1.2, shaking=2.0, every=1.0, holes=()) -> Line:
    """A walk due north whose positions shake by some metres, as a watch among trees writes it.

    `holes` are parts in kilometres that weren't recorded.
    """
    times = np.arange(0, km * 1000 / speed + 1, every)
    aside = np.random.default_rng(5).normal(0, shaking, (2, len(times)))
    line = Line(
        times,
        LAT + (times * speed + aside[0]) / METRES_PER_DEGREE,
        LON + aside[1] / METRES_PER_DEGREE,
        np.full(len(times), 100.0),
    )
    kept = np.ones(len(times), bool)
    for starts, ends in holes:
        kept &= (times * speed < starts * 1000) | (times * speed > ends * 1000)
    return line.part(kept)


def fixes(line: Line) -> list[Fix]:
    return [
        Fix(START + timedelta(seconds=t), lat, lon, 100.0)
        for t, lat, lon in zip(
            line.times.tolist(), line.latitudes.tolist(), line.longitudes.tolist(), strict=True
        )
    ]


def test_a_shaking_walk_is_as_long_as_the_device_says():
    line = walk(shaking=0.6)
    assert line.metres > 11_000

    way = way_of(line, walked=True, total=10_000)

    assert (way.metres, way.source) == (10_000, Source.DEVICE)


def test_without_a_total_a_walk_takes_the_calmer_measurement():
    way = way_of(walk(shaking=0.35), walked=True)

    assert way.source is Source.LINE
    assert way.metres == pytest.approx(10_000, rel=0.03)


def test_a_line_that_shakes_too_much_is_in_doubt():
    assert way_of(walk(shaking=4), walked=True).source is Source.DOUBTFUL


def test_a_total_that_the_line_contradicts_is_in_doubt():
    line = walk(shaking=0)
    for total in (9_000, 12_000):
        way = way_of(line, walked=True, total=total)
        assert way.source is Source.DOUBTFUL
        assert way.metres == pytest.approx(10_000, rel=0.01)


def test_a_phone_that_writes_every_seven_seconds_is_believed():
    ridden = walk(40, speed=6, shaking=2, every=7)

    way = way_of(ridden, walked=False)

    assert (way.metres, way.source) == (pytest.approx(40_000, rel=0.01), Source.LINE)


@pytest.mark.parametrize("total", [None, 21_000])
def test_one_jump_can_fool_both_measurements_and_the_device(total):
    line = walk(20, speed=5, shaking=0)
    jumped = replace(
        line, latitudes=line.latitudes + (line.times > 2000) * 1000 / METRES_PER_DEGREE
    )

    assert way_of(jumped, walked=False, total=total).source is Source.DOUBTFUL


def test_a_sparse_line_cannot_vouch_for_an_arbitrary_total():
    line = walk(10, speed=5, shaking=0, every=60)

    assert way_of(line, walked=False, total=9_900).source is Source.DEVICE
    assert way_of(line, walked=False, total=1_000_000).source is Source.DOUBTFUL


@pytest.mark.parametrize("write", [fit, gpx, tcx])
def test_two_places_at_the_same_time_spoil_only_that_recording_even_after_a_scan(write):
    first = ride(hours=1)
    first[20] = replace(first[20], time=first[19].time)
    second = ride(start=START + timedelta(days=1), hours=1)
    second.insert(20, second[19])  # A repeated point in the same place is fine.
    recordings = read_track(write(first + second))[1]

    damaged, sound = spans_of(unpacked(packed(recordings)))
    assert damaged.length_by is Source.DOUBTFUL
    assert sound.length_by is Source.LINE


def test_a_hole_leaves_the_length_in_doubt_unless_the_device_knows():
    line = walk(shaking=0, holes=[(4, 5)])

    assert way_of(line, walked=True).source is Source.DOUBTFUL
    assert way_of(line, walked=True, total=10_900).source is Source.DEVICE


def test_ways_together_are_as_certain_as_the_least_certain():
    assert together([Source.DEVICE, Source.DEVICE]) is Source.DEVICE
    assert together([Source.DEVICE, Source.LINE]) is Source.LINE
    assert together([Source.LINE, Source.DOUBTFUL, Source.DEVICE]) is Source.DOUBTFUL


@pytest.mark.parametrize("write", [fit, tcx, gpx])
def test_the_file_says_how_long_and_how_far(write):
    [recording] = read_track(write(ride(hours=2), metres=40_100, seconds=7_000))[1]

    assert (recording.totals.metres, recording.totals.seconds) == (40_100, 7_000)


@pytest.mark.parametrize("write", [fit, tcx, gpx])
def test_a_file_without_totals_says_nothing(write):
    [recording] = read_track(write(ride(hours=2)))[1]

    assert (recording.totals.metres, recording.totals.seconds) == (None, None)


def test_the_total_of_a_file_isnt_that_of_one_of_its_days():
    days = [*ride(hours=2), *ride(hours=2, start=START + timedelta(days=1))]

    recordings = read_track(fit(days, metres=80_000, seconds=14_000))[1]

    assert len(recordings) == 2
    assert all(recording.totals.metres is None for recording in recordings)


def test_a_total_that_is_no_number_is_no_damage():
    payload = tcx(ride(hours=1), metres=20_000).replace(b"20000", b"twenty")

    [recording] = read_track(payload)[1]

    assert recording.totals.metres is None


def test_a_shaking_walk_from_a_file_keeps_the_device_total():
    [recording] = read_track(gpx(fixes(walk(4)), sport="hiking", metres=4_000))[1]
    assert recording.totals.metres == 4_000


def test_a_total_between_the_two_measurements_is_right():
    line = walk(shaking=0.6)

    way = way_of(line, walked=False, total=(10_000 + line.metres) / 2 + 400)

    assert way.source is Source.DEVICE


def test_positions_a_minute_apart_on_a_walk_are_no_holes():
    way = way_of(walk(4, shaking=0, every=60), walked=True)

    assert (way.metres, way.source) == (pytest.approx(4_000, rel=0.05), Source.LINE)


def test_a_device_that_did_not_count_the_hole_is_believed():
    line = walk(shaking=0, holes=[(4, 7)])

    assert way_of(line, walked=True, total=7_000).source is Source.DEVICE
