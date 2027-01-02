"""Metres climbed: the device's own total first, a careful count without one, else nothing."""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from immich_memories.tracks import reading
from immich_memories.tracks.climbing import climb_of
from immich_memories.tracks.line import Line
from immich_memories.tracks.reading import TrackKind, read_track
from tests.tracks.synthetic import LAT, LON, METRES_PER_DEGREE, Fix, fit, gpx, ride

KM = np.arange(0, 20_001, 10.0)


def over(heights, *, metres=KM) -> Line:
    """A steady way due north over these heights."""
    heights = np.broadcast_to(np.asarray(heights, float), metres.shape).copy()
    longitudes = np.full(metres.shape, LON)
    return Line(metres / 5, LAT + metres / METRES_PER_DEGREE, longitudes, heights)


def waves(high: float, long: float):
    return 200 + high / 2 * np.sin(2 * np.pi * KM / long)


def noise(metres: float, points: int) -> np.ndarray:
    """What a satellite position is worth in height: it drifts, by many metres."""
    steps = np.random.default_rng(7).normal(0, metres, (KM.size - 1) // points + 2)
    return np.interp(np.arange(KM.size), np.arange(steps.size) * points, steps)


def test_rolling_hills_count_in_full():
    """Ten hills of 30 m, each two kilometres long: an average over too much loses them."""
    assert climb_of(over(waves(30, 2000))) == pytest.approx(300, rel=0.06)


def test_the_flicker_of_a_barometer_is_no_climb():
    flicker = np.where(np.arange(KM.size) % 2, 0.2, -0.2)
    assert climb_of(over(100 + flicker)) == 0
    assert climb_of(over(waves(200, 10_000) + flicker)) == pytest.approx(400, rel=0.03)


def test_heights_that_wander_say_nothing():
    """A phone's heights on a flat ride look like hundreds of metres; so do they on a hill."""
    for ground in (100, waves(60, 5000)):
        assert climb_of(over(ground + noise(8, 15))) is None


def test_heights_on_half_of_the_points_say_nothing():
    heights = waves(200, 10_000)
    heights[::2] = np.nan
    assert climb_of(over(heights)) is None
    assert climb_of(over(np.nan)) is None


def test_a_line_that_jumps_around_the_world_is_no_more_work():
    far = replace(over(100), latitudes=np.where(np.arange(KM.size) % 2, 60.0, -60.0))
    assert climb_of(far) == 0


@pytest.mark.parametrize(("write", "kind"), [(fit, TrackKind.FIT), (gpx, TrackKind.GPX)])
def test_the_total_in_the_file_wins_over_its_altitudes(write, kind):
    found, (recording,) = read_track(write(ride(hours=2), climb=640))

    assert found is kind
    assert recording.climb == 640


@pytest.mark.parametrize("write", [fit, gpx])
def test_a_file_without_a_total_is_counted(write):
    fixes = [Fix(f.time, f.lat, f.lon, 5.0 * min(i, 240 - i)) for i, f in enumerate(ride(hours=2))]
    (recording,) = read_track(write(fixes))[1]
    assert recording.climb == pytest.approx(600, rel=0.03)


@pytest.mark.parametrize("base", [-6000, 10000, float("nan")])
def test_bad_heights_cannot_make_a_climb_or_cost_the_route(base):
    points = [replace(f, alt=base + 5 * i) for i, f in enumerate(ride(hours=1))]
    (recording,) = read_track(gpx(points))[1]

    assert recording.climb is None
    assert len(recording.line) == len(points)
    assert np.isnan(recording.line.altitudes).all()


@pytest.mark.parametrize("write", [fit, gpx])
def test_a_device_cannot_claim_more_climbing_than_the_whole_ride(write):
    (recording,) = read_track(write(ride(hours=1), climb=60_000))[1]

    assert recording.climb is None


@pytest.mark.parametrize(("total", "expected"), [(2000, None), (640, 640)])
def test_a_flat_25_km_recorded_every_100_metres_can_miss_only_so_many_hills(total, expected):
    points = [replace(p, alt=50) for p in ride(hours=25 / 12, kmh=12, every=30)]
    (recording,) = read_track(gpx(points, climb=total))[1]

    assert recording.climb == expected


def test_a_total_of_nothing_is_a_total():
    fixes = [Fix(f.time, f.lat, f.lon, 5.0 * i) for i, f in enumerate(ride(hours=1))]
    assert read_track(fit(fixes, climb=0))[1][0].climb == 0


@pytest.mark.parametrize("total", ["", "many", "-5", "nan", "inf"])
def test_a_total_that_is_no_number_is_none(total):
    payload = gpx(ride(hours=1), climb=640).replace(b">640<", f">{total}<".encode())
    (recording,) = read_track(payload)[1]
    assert recording.climb == recording.climb != 640


def test_two_tracks_have_a_total_only_when_both_say_it():
    """A long file reaches the reader in several documents; its total still counts once."""
    whole = gpx(ride(hours=2, every=1), climb=640)
    assert len(ride(hours=2, every=1)) < 10_000 < len(long := ride(hours=6, every=1))
    assert read_track(gpx(long, climb=640))[1][0].climb == 640

    half = whole.index(b"<trk>")
    later = gpx(ride(hours=1, start=long[7300].time), climb=99)
    second = later[later.index(b"<trk>") : later.index(b"</gpx>")]
    both = whole.replace(b"</gpx>", second + b"</gpx>")
    assert half and read_track(both)[1][0].climb == 739
    silent = second.replace(b">99<", b"><")
    assert read_track(whole.replace(b"</gpx>", silent + b"</gpx>"))[1][0].climb != 640


def test_a_total_of_several_days_is_no_days_own(monkeypatch):
    """The file says what the whole trip climbed; each day is counted by itself."""
    monkeypatch.setattr(reading, "climb_of", lambda _: 12.0)
    first = ride(hours=2)
    second = ride(hours=2, start=first[-1].time.replace(day=2))

    recordings = read_track(fit(first + second, climb=3000))[1]

    assert [recording.climb for recording in recordings] == [12.0, 12.0]
