"""Power, from the file to the store and the render worker: what a device wrote, and only that."""

from __future__ import annotations

import io
from dataclasses import replace

import numpy as np
import pytest
import sqlalchemy as sa

from immich_memories.db import open_store
from immich_memories.db.tables import tracks as stored
from immich_memories.tracks import index, scanning
from immich_memories.tracks.kept_lines import packed, unpacked
from immich_memories.tracks.library import TrackLibrary
from immich_memories.tracks.power import mean_power
from immich_memories.tracks.reading import read_track
from immich_memories.tracks.scanning import read_of
from tests.tracks.synthetic import Fix, fit, gpx, ride, tcx


def _ridden(*watts: int | None) -> list[Fix]:
    """Ten minutes, a point a second, in as many equal parts as there are watts."""
    fixes = ride(hours=1 / 6, every=1)
    return [replace(fix, watts=watts[n * len(watts) // len(fixes)]) for n, fix in enumerate(fixes)]


def _line_of(payload: bytes):
    [recording] = read_track(payload)[1]
    return recording.line


@pytest.mark.parametrize("write", [fit, tcx, gpx])
def test_every_format_gives_its_power_point_by_point(write):
    powers = _line_of(write(_ridden(200, 0, None, 240))).powers

    assert (powers[10], powers[200], powers[-10]) == (200, 0, 240)
    assert np.isnan(powers[400])


def test_rolling_counts_and_a_silent_sensor_does_not():
    assert mean_power(_line_of(fit(_ridden(200, 0)))) == pytest.approx(100, abs=1)
    # One part in twenty is missing.
    mostly = _line_of(fit(_ridden(*[200] * 19, None)))
    assert mean_power(mostly) == pytest.approx(200)


@pytest.mark.parametrize("watts", [(None,), (200, None), (0,)])
def test_a_line_mostly_without_power_has_no_average(watts):
    assert mean_power(_line_of(fit(_ridden(*watts)))) is None


def test_the_average_is_the_one_of_the_device():
    assert mean_power(_line_of(fit(_ridden(200), watts=204))) == pytest.approx(204)
    # Points that say something else than the device are not to be believed, and nor is it.
    assert mean_power(_line_of(fit(_ridden(200), watts=260))) is None


@pytest.mark.parametrize("name", ["power", "ns3:power"])
def test_a_gpx_gives_the_plain_word_for_it_whoever_wrote_it(name):
    written = gpx(_ridden(200, 0, 260)).replace(b"pwr:PowerInWatts", name.encode())
    powers = _line_of(written.replace(b"<gpx ", b'<gpx xmlns:ns3="urn:somebody" ')).powers

    assert (powers[10], powers[300], powers[-10]) == (200, 0, 260)


@pytest.mark.parametrize("scale", [0.001, 0.00134, 10, 1000])
def test_another_unit_shows_nothing(scale):
    fixes = [replace(fix, watts=fix.watts * scale) for fix in _ridden(180, 260)]

    assert np.isnan(_line_of(gpx(fixes)).powers).all()


def test_one_impossible_moment_costs_only_itself():
    fixes = _ridden(200)
    fixes[30] = replace(fixes[30], watts=65535)

    powers = _line_of(gpx(fixes)).powers

    assert np.isnan(powers[30]) and powers[31] == 200


def test_power_is_kept_with_the_line_and_an_older_archive_has_none():
    [recording] = read_track(fit(_ridden(200, 0, None, 240)))[1]

    [again] = unpacked(packed([recording]))

    assert np.array_equal(again.line.powers, recording.line.powers, equal_nan=True)

    with np.load(io.BytesIO(packed([recording]))) as kept:
        before = {"names": kept["names"], "line0": kept["line0"][:4]}
    archive = io.BytesIO()
    np.savez_compressed(archive, **before)
    [older] = unpacked(archive.getvalue())
    assert np.isnan(older.line.powers).all()
    assert np.array_equal(older.line.altitudes, again.line.altitudes)


def test_an_older_version_of_the_file_is_read_again_after_the_new_ones(tmp_path, monkeypatch):
    library = TrackLibrary(tmp_path / "tracks")
    library.ensure_folder()
    old = library.add(fit(_ridden(210)), "old.fit").track
    with open_store().begin() as connection:
        connection.execute(sa.update(stored).values(reader=index.READER_VERSION - 1))
    (library.folder / "new.fit").write_bytes(fit(ride(hours=1)))
    monkeypatch.setattr(scanning, "SETTLE_S", 0.0)
    read = []
    monkeypatch.setattr(scanning, "read_of", lambda *a: read.append(a) or read_of(*a))

    # It can be used all the while.
    assert len(library.recordings(old)) == 1
    library.refresh()
    library.refresh()

    assert [len(payload) for payload, _ in read] == [
        (library.folder / name).stat().st_size for name in ("new.fit", old.name)
    ]


def test_a_part_of_a_line_keeps_its_power():
    line = _line_of(fit(_ridden(200, 300)))

    halves = line.split(np.arange(1, len(line)) == len(line) // 2)

    assert [round(mean_power(half)) for half in halves] == [200, 300]
    assert mean_power(type(line).joined(halves)) == pytest.approx(mean_power(line))
