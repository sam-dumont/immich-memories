"""The lines kept beside the originals: the same as reading them, and never needed."""

from __future__ import annotations

import numpy as np
import pytest

from immich_memories.tracks import library as library_module
from immich_memories.tracks.kept_lines import LINES_FOLDER, KeptLines
from immich_memories.tracks.library import TrackLibrary
from immich_memories.tracks.reading import read_track
from tests.tracks.outings import keep, out
from tests.tracks.synthetic import fit, ride


@pytest.fixture
def tracks(tmp_path) -> TrackLibrary:
    library = TrackLibrary(tmp_path / "tracks")
    library.ensure_folder()
    return library


@pytest.fixture
def parsed(monkeypatch) -> list[int]:
    """The size of every original that was parsed."""
    sizes: list[int] = []

    def counting(payload):
        sizes.append(len(payload))
        return read_track(payload)

    monkeypatch.setattr(library_module, "read_track", counting)
    return sizes


def kept_files(tracks: TrackLibrary):
    return sorted((tracks.folder / LINES_FOLDER).glob("*"))


def test_a_file_is_parsed_once_and_its_line_stays_the_same(tracks, parsed):
    keep(tracks, "walk", out(10), "hiking")
    (track,) = tracks.refresh().tracks
    (original,) = read_track((tracks.folder / track.name).read_bytes())[1]

    (kept,) = TrackLibrary(tracks.folder).recordings(track)

    assert len(parsed) == 1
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

    tracks._lines.keep("some-id", [recording])
    (again,) = tracks._lines.get("some-id")

    assert np.array_equal(again.line.altitudes, line.altitudes, equal_nan=True)


def test_a_damaged_line_is_read_from_the_original_again(tracks, parsed):
    keep(tracks, "walk", out(10))
    (track,) = tracks.refresh().tracks
    (path,) = kept_files(tracks)
    path.write_bytes(path.read_bytes()[:-40])

    assert len(tracks.recordings(track)) == 1
    assert len(parsed) == 2
    assert len(tracks.recordings(track)) == 1
    assert len(parsed) == 2


@pytest.mark.parametrize("by_hand", [True, False])
def test_the_line_goes_with_its_original(tracks, by_hand):
    keep(tracks, "walk", out(10))
    keep(tracks, "other", out(12, day=2))
    first, _ = tracks.refresh().tracks
    assert len(kept_files(tracks)) == 2

    if by_hand:
        (tracks.folder / first.name).unlink()
        tracks.refresh()
    else:
        tracks.delete(first.id)

    assert [path.name.startswith(first.id) for path in kept_files(tracks)] == [False]


def test_the_lines_are_private_and_no_tracks_of_their_own(tracks):
    keep(tracks, "walk", out(10))
    tracks.refresh()

    assert tracks.refresh().files == 1
    assert (tracks.folder / LINES_FOLDER).stat().st_mode & 0o077 == 0
    assert all(path.stat().st_mode & 0o077 == 0 for path in kept_files(tracks))


def test_what_the_device_said_is_kept_with_the_line(tmp_path):
    [recording] = read_track(fit(ride(hours=1), climb=120, metres=20_000, seconds=3_500))[1]
    kept = KeptLines(tmp_path)
    kept.keep("a", [recording])

    [again] = kept.get("a")

    assert again.totals == recording.totals
    assert again.totals.seconds == 3_500
