"""Reading GPX, TCX and FIT: the route comes out, nothing else does, and damage is one answer."""

from __future__ import annotations

import gzip
import logging
import random
import time
import tracemalloc
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import numpy as np
import pytest

from immich_memories.tracks import reading, sieve
from immich_memories.tracks.files import spans_of
from immich_memories.tracks.measuring import Source
from immich_memories.tracks.reading import (
    MAX_TRACK_BYTES,
    TrackKind,
    TrackProblem,
    TrackUnreadable,
    read_track,
)
from tests.tracks.synthetic import START, Fix, fit, gpx, ride, tcx

WRITERS = {TrackKind.GPX: gpx, TrackKind.TCX: tcx, TrackKind.FIT: fit}


def problem_of(payload: bytes) -> TrackProblem:
    with pytest.raises(TrackUnreadable) as caught:
        read_track(payload)
    assert str(caught.value) == caught.value.problem.value
    assert caught.value.__suppress_context__ or caught.value.__context__ is None
    return caught.value.problem


@pytest.mark.parametrize("kind", WRITERS)
def test_each_format_gives_the_same_route(kind):
    fixes = ride(hours=1)
    found, (recording,) = read_track(WRITERS[kind](fixes))

    assert found is kind
    line = recording.line
    assert line.start == START.timestamp()
    assert line.seconds == 3600
    assert np.allclose(line.latitudes, [f.lat for f in fixes], atol=1e-6)
    assert np.allclose(line.longitudes, [f.lon for f in fixes], atol=1e-6)
    assert np.allclose(line.altitudes, [f.alt for f in fixes], atol=0.2)
    assert line.metres == pytest.approx(20_000, rel=0.001)
    assert recording.sport in {"cycling", "biking"}


@pytest.mark.parametrize(
    ("sport", "usual", "fast", "source"),
    [
        ("running", 10, 90, Source.DOUBTFUL),
        ("cycling", 25, 75, Source.LINE),
        ("hiking", 4, 30, Source.LINE),
    ],
)
def test_five_fast_minutes_in_the_middle_of_an_outing(sport, usual, fast, source):
    fixes = ride(hours=20 / 60, kmh=usual)
    for minutes, kmh in ((5, fast), (20, usual)):
        last = fixes[-1]
        fixes.extend(ride(start=last.time, lat=last.lat, hours=minutes / 60, kmh=kmh)[1:])

    _, recordings = read_track(gpx(fixes, sport=sport))
    (span,) = spans_of(recordings)

    assert span.length_by is source


def test_a_drive_home_cannot_make_a_running_recording_trustworthy_again():
    # The five-minute drive takes the average above the 25 km/h limit for a run.
    run = ride(hours=20 / 60, kmh=10)
    last = run[-1]
    drive = ride(start=last.time, lat=last.lat, hours=5 / 60, kmh=90)
    data = gpx(run + drive[1:], sport="running", metres=10_833, seconds=1500)

    _, recordings = read_track(data)
    (span,) = spans_of(recordings)

    assert span.length_by is Source.DOUBTFUL


@pytest.mark.parametrize("kind", [TrackKind.GPX, TrackKind.TCX])
def test_names_are_gone_before_a_reader_sees_the_file(kind, monkeypatch):
    """The libraries would keep them; they get a document that no longer has them."""
    seen: list[bytes] = []
    real = reading._route_only

    def spy(*args, **kwargs):
        for document in real(*args, **kwargs):
            seen.append(document)
            yield document

    monkeypatch.setattr(reading, "_route_only", spy)
    read_track(WRITERS[kind](ride(hours=0.1)))

    assert seen and b"Secret" not in b"".join(seen)


@pytest.mark.parametrize("kind", [TrackKind.GPX, TrackKind.TCX])
def test_a_long_file_is_read_in_parts_and_nothing_is_lost(kind, monkeypatch):
    whole = read_track(WRITERS[kind](ride(hours=1)))
    monkeypatch.setattr(sieve, "_POINTS_A_DOCUMENT", 7)
    _, (in_parts,) = read_track(WRITERS[kind](ride(hours=1)))

    assert np.array_equal(in_parts.line.times, whole[1][0].line.times)
    assert np.array_equal(in_parts.line.altitudes, whole[1][0].line.altitudes)
    assert in_parts.sport == whole[1][0].sport


def test_a_recording_prints_no_position():
    _, (recording,) = read_track(gpx(ride(hours=0.1)))

    assert "30" not in repr(recording).replace("sport", "")


BOMB = (
    '<!DOCTYPE gpx [<!ENTITY a "aaaaaaaaaa">'
    + "".join(f'<!ENTITY {chr(98 + i)} "{f"&{chr(97 + i)};" * 10}">' for i in range(9))
    + "]>"
)
EXTERNAL = '<!DOCTYPE gpx [<!ENTITY x SYSTEM "file:///etc/passwd">]>'


@pytest.mark.parametrize("head", [BOMB, EXTERNAL])
def test_entities_are_refused_at_once(head):
    payload = gpx(ride(hours=0.1), head=head).replace(b"cycling", b"&x;&j;")
    began = time.monotonic()

    assert problem_of(payload) is TrackProblem.DAMAGED
    assert time.monotonic() - began < 2


def test_a_silence_of_hours_starts_another_recording():
    later = START + timedelta(hours=20)
    _, recordings = read_track(gpx(ride(hours=1) + ride(start=later, hours=2)))

    assert [r.line.seconds for r in recordings] == [3600, 7200]


def test_what_is_not_a_track_says_so():
    assert problem_of(b"\x89PNG\r\n\x1a\n" + b"0" * 40) is TrackProblem.NOT_A_TRACK
    assert problem_of(b"") is TrackProblem.NOT_A_TRACK
    assert problem_of(b"<html><gpx></gpx></html>") is TrackProblem.NOT_A_TRACK


def test_a_planned_route_without_times_has_no_route_to_match():
    planned = gpx(ride(hours=0.1)).replace(b"<time>", b"<cmt>").replace(b"</time>", b"</cmt>")

    assert problem_of(planned) is TrackProblem.NO_ROUTE


@pytest.mark.parametrize("kind", WRITERS)
def test_size_and_points_are_bounded(kind, monkeypatch):
    for module in (reading, sieve):
        monkeypatch.setattr(module, "MAX_TRACK_POINTS", 50)
    assert problem_of(WRITERS[kind](ride(hours=1))) is TrackProblem.TOO_LARGE
    monkeypatch.setattr(reading, "MAX_TRACK_BYTES", 10)
    assert problem_of(gpx(ride(hours=0.01))) is TrackProblem.TOO_LARGE


def test_a_file_past_a_limit_is_refused_before_a_reader_sees_it(monkeypatch):
    """What a parser builds of 25 MB is a gigabyte: it must never be asked to."""
    monkeypatch.setattr(sieve, "MAX_TRACK_POINTS", 50)
    read: list[bytes] = []
    monkeypatch.setattr("gpxpy.parse", lambda document, **_: read.append(document))

    assert problem_of(gpx(ride(hours=1))) is TrackProblem.TOO_LARGE
    assert not read


@pytest.mark.parametrize(
    "inside",
    [
        pytest.param("<a>" * 200_000, id="depth"),
        pytest.param("<a " + " ".join(f'b{n}=""' for n in range(200_000)) + "/>", id="attributes"),
        pytest.param("".join(f"<n{n}/>" for n in range(200_000)), id="names"),
        pytest.param(f'<a b="{"x" * 2**21}"/>', id="one-long-tag"),
        pytest.param(f"<trk><type>{'x' * 2**21}</type></trk>", id="one-long-text"),
    ],
)
def test_an_xml_file_made_to_fill_the_memory_is_refused(inside):
    payload = f'<gpx version="1.1">{inside}</gpx>'.encode()
    tracemalloc.start()
    try:
        assert problem_of(payload) is TrackProblem.TOO_LARGE
        assert tracemalloc.get_traced_memory()[1] < 40 * 1024**2
    finally:
        tracemalloc.stop()


def test_a_fit_file_of_messages_without_positions_has_a_limit_too(monkeypatch):
    monkeypatch.setattr(reading, "MAX_FIT_MESSAGES", 50)
    nowhere = [Fix(f.time, 0.0, 0.0) for f in ride(hours=1)]

    assert problem_of(fit(nowhere)) is TrackProblem.TOO_LARGE


def test_files_that_come_in_together_are_read_one_at_a_time(monkeypatch):
    reading_now, most = [], []
    real = reading.Line.of

    def slow(points):
        reading_now.append(1)
        most.append(len(reading_now))
        time.sleep(0.02)
        reading_now.pop()
        return real(points)

    monkeypatch.setattr(reading.Line, "of", slow)
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(read_track, [gpx(ride(hours=0.1))] * 4))

    assert max(most) == 1


@pytest.mark.parametrize("lon", [-120.0, 0.0, 140.0])
def test_a_watch_that_ran_for_days_gives_one_recording_a_day(lon):
    """Cut in the night where it was recorded, on whatever continent."""
    dawn = START.replace(hour=0) + timedelta(hours=8 - lon / 15)
    _, recordings = read_track(gpx(ride(start=dawn, hours=58, kmh=1, lon=lon, every=600)))

    # From 8 in the morning to 6 in the evening two days later, by the sun.
    assert [round(r.line.seconds / 3600) for r in recordings] == [19, 24, 15]


def test_a_night_out_stays_one_recording():
    evening = START.replace(hour=20)

    assert len(read_track(gpx(ride(start=evening, hours=12)))[1]) == 1


def test_impossible_positions_are_left_out():
    fixes = ride(hours=0.1)
    payload = gpx(fixes).replace(f'lat="{fixes[3].lat:.7f}"'.encode(), b'lat="999"')
    payload = payload.replace(
        f'lat="{fixes[4].lat:.7f}" lon="{fixes[4].lon:.7f}"'.encode(), b'lat="0" lon="0"'
    )

    _, (recording,) = read_track(payload)

    assert len(recording.line) == len(fixes) - 2


@pytest.mark.parametrize("kind", WRITERS)
def test_damage_of_any_kind_is_a_reason_and_never_another_error(kind, caplog):
    """Cut short, bytes flipped, chunks removed: a route or a TrackUnreadable, nothing else."""
    caplog.set_level(logging.DEBUG)
    whole = WRITERS[kind](ride(hours=0.1))
    chance = random.Random(7)
    refused = 0
    for _ in range(300):
        damaged = bytearray(whole[: chance.randrange(1, len(whole) + 1)])
        for _ in range(chance.randrange(4)):
            damaged[chance.randrange(len(damaged))] = chance.randrange(256)
        try:
            read_track(bytes(damaged))
        except TrackUnreadable:
            refused += 1
    assert refused > 200
    assert "trkpt" not in caplog.text


def test_a_fit_file_with_a_wrong_checksum_is_damaged():
    payload = bytearray(fit(ride(hours=0.1)))
    payload[60] ^= 0xFF

    assert problem_of(bytes(payload)) is TrackProblem.DAMAGED


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param(fit(ride(hours=1), maker=260), id="fit-maker"),
        pytest.param(fit(ride(hours=1), detail=58), id="fit-virtual"),
        pytest.param(fit(ride(hours=1), detail=6), id="fit-indoor"),
        pytest.param(gpx(ride(hours=1), sport="VirtualRide"), id="gpx-virtual"),
        pytest.param(gpx(ride(hours=1), maker="Zwift"), id="gpx-maker"),
        pytest.param(tcx(ride(hours=1), maker="Zwift"), id="tcx-maker"),
    ],
)
def test_a_ride_on_the_spot_is_refused_wherever_it_says_it_went(payload):
    with pytest.raises(TrackUnreadable) as refused:
        read_track(payload)

    assert refused.value.problem is TrackProblem.NOT_OUTDOORS


def test_blanks_before_the_xml_declaration_are_not_damage():
    kind, recordings = read_track(b"          " + tcx(ride(hours=1)))

    assert kind is TrackKind.TCX and len(recordings) == 1


def test_a_packed_file_is_read_like_the_plain_one():
    payload = fit(ride(hours=1))

    kind, (recording,) = read_track(gzip.compress(payload))
    _, (plain,) = read_track(payload)

    assert kind is TrackKind.FIT
    assert (len(recording.line), recording.line.metres) == (len(plain.line), plain.line.metres)


@pytest.mark.parametrize(
    ("packed", "problem"),
    [
        (gzip.compress(b"notes"), TrackProblem.NOT_A_TRACK),
        (gzip.compress(fit(ride(hours=1)))[:-20], TrackProblem.DAMAGED),
        (b"\x1f\x8bnothing of the kind", TrackProblem.DAMAGED),
        # Twenty-odd kilobytes that unfold into more than any track may hold.
        (gzip.compress(b" " * (MAX_TRACK_BYTES + 1)), TrackProblem.TOO_LARGE),
    ],
    # The packed bytes hold the time they were packed: as names they differ between workers.
    ids=["notes", "cut-short", "not-gzip", "unfolds-too-large"],
)
def test_a_packed_file_has_the_same_limits_unpacked(packed, problem):
    with pytest.raises(TrackUnreadable) as refused:
        read_track(packed)
    assert refused.value.problem is problem


@pytest.mark.parametrize("count", [3, 20])
def test_points_without_power_or_heart_rate_keep_their_own_positions(count):
    points = ((float(m), 1.0 + m, 2.0, None) for m in range(count))

    line = reading.Line.of(points)

    np.testing.assert_array_equal(line.times, np.arange(count))
    np.testing.assert_array_equal(line.latitudes, np.arange(count) + 1.0)
    assert np.isnan(line.powers).all()
    assert np.isnan(line.hearts).all()
