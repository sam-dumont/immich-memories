"""The lines kept in the store: the same as reading the original, and never needed."""

from __future__ import annotations

import numpy as np
import pytest
import sqlalchemy as sa

from immich_memories.db import open_store
from immich_memories.db.tables import track_lines
from immich_memories.tracks.kept_lines import packed, unpacked
from immich_memories.tracks.library import TrackLibrary
from immich_memories.tracks.reading import TrackUnreadable, read_track
from tests.tracks.outings import keep, out
from tests.tracks.synthetic import fit, ride


@pytest.fixture
def tracks(tmp_path) -> TrackLibrary:
    library = TrackLibrary(tmp_path / "tracks")
    library.ensure_folder()
    return library


def test_a_line_comes_back_as_it_was_read_without_its_original(tracks):
    keep(tracks, "walk", out(10), "hiking")
    (track,) = tracks.refresh().tracks
    (original,) = read_track((tracks.folder / track.name).read_bytes())[1]
    (tracks.folder / track.name).unlink()

    (kept,) = TrackLibrary(tracks.folder).recordings(track)

    for name in ("sport", "detail", "climb"):
        assert getattr(kept, name) == getattr(original, name)
    for name, close in (("times", 1e-3), ("latitudes", 1e-7), ("longitudes", 1e-7)):
        assert np.allclose(
            getattr(kept.line, name), getattr(original.line, name), atol=close, rtol=0
        )
    assert np.allclose(kept.line.altitudes, original.line.altitudes, atol=0.01, equal_nan=True)


def test_unknown_altitudes_stay_unknown(tracks):
    keep(tracks, "walk", out(3))
    (track,) = tracks.refresh().tracks
    (recording,) = tracks.recordings(track)
    line = recording.line
    line.altitudes[:] = np.where(np.arange(len(line)) % 3, 120.25, np.nan)

    (again,) = unpacked(packed([recording]))

    assert np.array_equal(again.line.altitudes, line.altitudes, equal_nan=True)


def _damage() -> None:
    with open_store().begin() as connection:
        content = connection.execute(sa.select(track_lines.c.lines)).scalar_one()
        connection.execute(sa.update(track_lines).values(lines=content[:-40]))


def test_a_damaged_line_is_read_from_the_original_again(tracks):
    keep(tracks, "walk", out(10))
    (track,) = tracks.refresh().tracks
    _damage()

    assert len(tracks.recordings(track)) == 1
    # It is mended: the original isn't needed a second time.
    (tracks.folder / track.name).unlink()
    assert len(tracks.recordings(track)) == 1


def test_a_damaged_line_without_its_original_is_no_line(tracks):
    keep(tracks, "walk", out(10))
    (track,) = tracks.refresh().tracks
    _damage()
    (tracks.folder / track.name).unlink()

    with pytest.raises(TrackUnreadable):
        tracks.recordings(track)


def test_what_the_device_said_is_kept_with_the_line():
    [recording] = read_track(fit(ride(hours=1), climb=120, metres=20_000, seconds=3_500))[1]

    [again] = unpacked(packed([recording]))

    assert again.totals == recording.totals
    assert again.totals.seconds == 3_500
