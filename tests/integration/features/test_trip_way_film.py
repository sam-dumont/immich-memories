"""A trip's opening map and the moves between its places show the way that was recorded: from the
track files in the owner's folder to the frames of the finished film."""

from __future__ import annotations

import subprocess
from pathlib import Path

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

        root = tmp_path / name
        root.mkdir()
        with slice_library(root, fake_immich) as server:
            return make_film(root, server, *_TRIP, *asked, env=outbound_trap.env(), prepare=prepare)

    return film


def _maps(film: FilmSlice) -> np.ndarray:
    """The frames of the film's maps, two a second."""
    raw = subprocess.run(  # noqa: S603 -- fixed ffmpeg argv
        ["ffmpeg", "-v", "error", "-i", str(film.film)]
        + ["-vf", f"fps={1 / _EVERY},scale=640:360", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        capture_output=True,
        check=True,
    ).stdout
    frames = np.frombuffer(raw, np.uint8).reshape(-1, 360, 640, 3).astype(int)
    ground = (np.abs(frames - _GROUND).max(axis=3) < 14).mean(axis=(1, 2)) > 0.5
    return frames[ground]


def _way(maps: np.ndarray, bare: np.ndarray) -> np.ndarray:
    """How much of the way's colour each map frame has that the same frame has not in a film
    without recordings: titles and names are nearly of that colour too."""
    of_the_way = np.abs(maps - _WAY).max(axis=3) < 60
    return (of_the_way & (np.abs(maps - bare).max(axis=3) > 40)).sum(axis=(1, 2))


@pytest.mark.feature("tracks.trip-maps")
def test_a_trip_that_was_recorded_shows_its_way_on_its_maps(make):
    recorded, plain = make("recorded", journey_files(), *_LONG), make("plain", {}, *_LONG)

    maps, bare = _maps(recorded), _maps(plain)
    assert len(bare) > 4
    # A map is as long with a way as without one.
    assert len(maps) == len(bare)
    assert (_way(maps, bare) > 100).mean() > 0.2
    assert "50." not in "".join(p.name for p in recorded.film.parent.rglob("*"))


@pytest.mark.feature("tracks.trip-maps")
def test_a_trip_in_privacy_mode_shows_no_way(make):
    asked = ("--privacy-mode", *_LONG)
    maps, bare = _maps(make("private", journey_files(), *asked)), _maps(make("bare", {}, *asked))

    assert len(maps) == len(bare) > 4
    assert not _way(maps, bare).any()
