"""A trip's opening map and the moves between its places show the way that was recorded: from the
track files in the owner's folder to the frames of the finished film."""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np
import pytest
import yaml

from immich_memories.titles.map_look import ON_PAPER
from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import OutboundTrap, UserHome
from tests.integration.features.film_slice import FilmSlice, make_film, slice_library
from tests.integration.features.recordings import GROUND_WITHOUT_TILES, journey_files, lay

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own, with recordings")

_TRIP = ("--memory-type", "trip", "--year", "2025", "--trip-index", "1", "--include-photos")
_WAY = ON_PAPER.line
# What a map stands on when no tile can be had: the trap refuses them all.
_GROUND = GROUND_WITHOUT_TILES
_EVERY = 0.5
# Long enough for an opening map with the whole way: a shorter film's maps leave it no time.
_LONG = ("--duration", "100")


@pytest.fixture
def make(tmp_path: Path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap):
    """The trip's film with its map tiles switched on, and these files in the owner's folder."""

    def film(name: str, files: dict[str, bytes], *asked: str) -> FilmSlice:
        def prepare(home: UserHome) -> None:
            config = yaml.safe_load(home.config_path.read_text())
            config["network"] = {**config.get("network", {}), "map_tiles": True}
            home.write_config(config)
            lay(home, files)
            if files:
                # A film looks for new files for only ten seconds. These maps need the whole trip.
                scan = home.run("tracks", "scan")
                assert scan.returncode == 0, scan.explain()

        root = tmp_path / name
        root.mkdir()
        with slice_library(root, fake_immich) as server:
            return make_film(root, server, *_TRIP, *asked, env=outbound_trap.env(), prepare=prepare)

    return film


def _maps(film: FilmSlice) -> tuple[list[int], np.ndarray]:
    """Count every frame of each map and sample twice a second from its own start.

    A recording can change the shots between maps. Sampling the whole film twice a second
    loses a sample on a 6.8 second map when the preceding shot grows by just two frames.
    """
    video = cv2.VideoCapture(str(film.film))
    step = video.get(cv2.CAP_PROP_FPS) * _EVERY
    # OpenCV reads BGR. Keep pixels less than 14 levels from the paper in every channel.
    low = tuple(c - 13 for c in _GROUND[::-1])
    high = tuple(c + 13 for c in _GROUND[::-1])
    lengths: list[int] = []
    frames = []
    sample = None
    try:
        for _ in range(int(video.get(cv2.CAP_PROP_FRAME_COUNT))):
            ok, frame = video.read()
            assert ok
            small = cv2.resize(frame, (640, 360))
            ground = cv2.inRange(small, low, high)
            if cv2.countNonZero(ground) <= ground.size / 2:
                sample = None
                continue
            if sample is None:
                lengths.append(0)
                sample = step / 2
            if lengths[-1] == int(sample):
                frames.append(small[:, :, ::-1])
                sample += step
            lengths[-1] += 1
    finally:
        video.release()
    return lengths, np.asarray(frames, dtype=np.int16)


def _way(maps: np.ndarray, bare: np.ndarray) -> np.ndarray:
    """How much of the way's colour each map frame has that the same frame has not in a film
    without recordings: titles and names are nearly of that colour too."""
    of_the_way = np.abs(maps - _WAY).max(axis=3) < 60
    return (of_the_way & (np.abs(maps - bare).max(axis=3) > 40)).sum(axis=(1, 2))


@pytest.mark.feature("tracks.trip-maps")
def test_a_trip_that_was_recorded_shows_its_way_on_its_maps(make):
    recorded, plain = make("recorded", journey_files(), *_LONG), make("plain", {}, *_LONG)

    lengths, maps = _maps(recorded)
    plain_lengths, bare = _maps(plain)
    assert len(bare) > 4
    # A map is as long with a way as without one.
    assert lengths == plain_lengths
    assert len(maps) == len(bare)
    assert (_way(maps, bare) > 100).mean() > 0.2
    assert "50." not in "".join(p.name for p in recorded.film.parent.rglob("*"))


@pytest.mark.feature("tracks.trip-maps")
def test_a_trip_in_privacy_mode_shows_no_way(make):
    asked = ("--privacy-mode", *_LONG)
    lengths, maps = _maps(make("private", journey_files(), *asked))
    plain_lengths, bare = _maps(make("bare", {}, *asked))

    assert lengths == plain_lengths
    assert len(maps) == len(bare) > 4
    assert not _way(maps, bare).any()
