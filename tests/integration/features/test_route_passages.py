"""A film about one outing rides its route between two photos: from a track file in the owner's
folder to the frames of the finished film.

The map is read from the film's pixels alone: the photo before leaves into it, all of the route
stands still on it with its totals, and the next photo opens out of it, on the beats of the song.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from immich_memories.route_map.pace import MAP_SECONDS, SHORTEST_SECONDS
from immich_memories.titles.map_look import ON_PAPER
from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.film_slice import (
    COLOURS,
    FilmSlice,
    colour_share,
)
from tests.integration.features.recordings import (
    race_files,
)
from tests.integration.features.route_films import (
    MOVES,
    RACE,
    RaceFilm,
    draws_what_it_says,
    frame_of,
    letters_on,
    line_on,
    maps_of,
    race_films,
    shots_of,
)

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own, with a recording")

_LINE_COLOUR = ON_PAPER.line


@pytest.fixture
def make(tmp_path: Path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap) -> RaceFilm:
    return race_films(tmp_path, fake_immich, outbound_trap)


def _names_the_place_inside(film: FilmSlice, at: float) -> bool:
    """Whether there are letters in the middle of the course: that is where Immich's list has the
    town, and none of the photos was taken there."""
    line = line_on(film, at)
    (left, top), (right, bottom) = np.percentile(line, 25, axis=0), np.percentile(line, 75, axis=0)
    middle = frame_of(film, at)[round(top) : round(bottom), round(left) : round(right)]
    return bool((np.abs(middle - ON_PAPER.letters).max(axis=2) < 40).sum() > 60)


def _check(film: FilmSlice, beats) -> None:
    [unit] = maps_of(film)
    # It was drawn at the length its beats have.
    assert "stands still in the film" not in film.result.output
    starts = film.starts_at(unit)
    ends = starts + film.seconds_of(unit)
    assert SHORTEST_SECONDS - 0.6 < ends - starts < MAP_SECONDS + 1.0
    for at in (starts, ends):
        assert min(abs(at - beat) for beat in beats) < 0.1

    order, (before, after) = shots_of(film), unit.beside
    # Between two photos that follow each other: no film starts or ends on it.
    assert order.index(after) == order.index(before) + 1
    assert colour_share(film.frame_at(starts - 0.2), before) > 0.8
    # The photo moves at once, and is gone from the map when the marker rides.
    landing = [colour_share(film.frame_at(starts + at), before) for at in (0.05, 0.6, 1.2)]
    assert landing == sorted(landing, reverse=True) and landing[2] < 0.2, landing
    assert colour_share(film.frame_at(starts + 3), before) < 0.05

    # While it rides the picture changes; then all of the route stands still.
    riding = [frame_of(film, starts + at) for at in (2.4, 3.4)]
    assert np.abs(riding[0] - riding[1]).mean() > MOVES
    standing = [frame_of(film, at) for at in (ends - 2.6, ends - 1.8)]
    assert np.abs(standing[0] - standing[1]).mean() < MOVES / 2
    line = line_on(film, ends - 1.8)
    assert len(line) > 400
    draws_what_it_says(film, ends - 1.8, 270)
    assert np.all(line.min(axis=0) > 20) and np.all(line.max(axis=0) < (1260, 700))
    assert _names_the_place_inside(film, ends - 1.8)
    # The recording is a phone's, without a total: its length holds up, and is told.
    assert letters_on(film, ends - 1.8) >= 3

    # The next photo opens from its place: small a moment before the cut, whole on it.
    opening = [colour_share(film.frame_at(ends - left), after) for left in (1.3, 0.7, 0.3)]
    assert opening == sorted(opening) and opening[0] < 0.2, opening
    assert colour_share(film.frame_at(ends + 0.1), after) > 0.8
    # Nothing of the map is left on it.
    first, later = (frame_of(film, ends + at) for at in (0.04, 1.7))
    assert (np.abs(first - later).max(axis=2) > 60).mean() < 0.02


@pytest.mark.feature("tracks.route-map")
def test_a_race_rides_its_route_between_two_photos(make):
    film, beats, again = make(race_files())

    _check(film, beats)
    _check(again, beats)
    assert [unit.key for unit in maps_of(again)] == [unit.key for unit in maps_of(film)]
    # Nothing the run saved of its plan is a place.
    saved = json.dumps([dict(unit.options) for unit in maps_of(film)])
    assert not any(f"{picture.place.latitude:.2f}" in saved for picture in RACE)


@pytest.mark.feature("tracks.route-map")
def test_the_map_changes_no_shot_and_a_broken_file_or_privacy_mode_has_none(make):
    film, _, _ = make(race_files(), again=False)
    broken, _, _ = make({"private-race.gpx": b"<gpx>"}, name="broken", again=False)
    private, _, _ = make(race_files(), "--privacy-mode", name="private", again=False)

    assert maps_of(film)
    assert shots_of(film) == shots_of(broken)
    assert set(shots_of(film)) <= COLOURS.keys()
    assert not maps_of(broken)
    assert not any(private.drawn(unit) for unit in maps_of(private))


@pytest.mark.feature("tracks.route-map")
def test_a_film_with_one_photo_of_the_outing_has_no_map(make):
    film, _, _ = make(race_files(), again=False, pictures=RACE[:1])

    # The others of that day are from elsewhere, hours later.
    assert [shot for shot in shots_of(film) if shot.startswith("race-")] == [RACE[0].asset_id]
    assert not maps_of(film)
