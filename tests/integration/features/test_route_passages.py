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

from immich_memories.route_map.pace import MAP_SECONDS, READ_SECONDS, SHORTEST_SECONDS, WAIT_SECONDS
from immich_memories.titles.map_look import ON_PAPER
from tests.e2e import fake_immich as service
from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.film_slice import (
    COLOURS,
    FilmSlice,
    colour_share,
)
from tests.integration.features.recordings import (
    race_files,
    race_pictures,
)
from tests.integration.features.route_films import (
    AT_EITHER_END,
    MOVES,
    ONLY_A_MAP,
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
# Three things told, and three photos stopped for.
_LONGEST = MAP_SECONDS + 3 * READ_SECONDS + 3 * WAIT_SECONDS + 1.0


@pytest.fixture
def make(tmp_path: Path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap) -> RaceFilm:
    return race_films(tmp_path, fake_immich, outbound_trap)


def _names_the_place_beside_the_way(film: FilmSlice, at: float) -> bool:
    """The town is at the easternmost point of the course, away from the figures and credits."""
    line = line_on(film, at)
    right = round(line[:, 0].max())
    middle = round(np.median(line[line[:, 0] > right - 5, 1]))
    nearby = frame_of(film, at)[middle - 90 : middle + 90, right - 180 : right + 180]
    return bool((np.abs(nearby - ON_PAPER.letters).max(axis=2) < 40).sum() > 60)


def _check(film: FilmSlice, beats) -> None:
    [unit] = maps_of(film)
    # It was drawn at the length its beats have.
    assert "stands still in the film" not in film.result.output
    starts = film.starts_at(unit)
    ends = starts + film.seconds_of(unit)
    assert SHORTEST_SECONDS - 0.6 < ends - starts < _LONGEST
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
    # The runner passes the town two thirds of the way round. Its name fades before the totals.
    assert _names_the_place_beside_the_way(film, starts + 7.5)
    assert not _names_the_place_beside_the_way(film, ends - 1.8)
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
def test_a_race_rides_its_route_between_two_photos(make, monkeypatch):
    # WHY: Immich's place list normally puts the town in the middle of the circle,
    # kilometres from the course. Only a town beside the route belongs on the map.
    town = max((picture.place for picture in RACE), key=lambda place: place.longitude)
    place = {"name": town.city, "latitude": town.latitude, "longitude": town.longitude}
    monkeypatch.setattr(service, "PLACES", (place,))

    film, beats, again = make(race_files(), pictures=AT_EITHER_END)

    _check(film, beats)
    _check(again, beats)
    assert [unit.key for unit in maps_of(again)] == [unit.key for unit in maps_of(film)]
    # Nothing the run saved of its plan is a place.
    saved = json.dumps([dict(unit.options) for unit in maps_of(film)])
    assert not any(f"{picture.place.latitude:.2f}" in saved for picture in RACE)


@pytest.mark.feature("tracks.route-map")
def test_the_map_comes_back_between_the_photos_and_goes_on_from_where_it_was(make):
    # Photos through the first two thirds leave a full third of the line to draw at the end.
    film, _, _ = make(race_files(), again=False, pictures=RACE[:17:2], effects=ONLY_A_MAP)

    units = maps_of(film)
    assert len(units) > 1
    order, mapped = shots_of(film), 0.0
    # The moving ring has the same ink as the line. Count only pixels on the finished route.
    last = units[-1]
    whole = _line_of(film, film.starts_at(last) + film.seconds_of(last) - 1.7)
    was = np.zeros_like(whole)
    for unit in units:
        before, after = unit.beside
        assert order.index(after) == order.index(before) + 1
        starts, seconds = film.starts_at(unit), film.seconds_of(unit)
        ends, mapped = starts + seconds, mapped + seconds
        assert colour_share(film.frame_at(starts - 0.3), before) > 0.8
        assert colour_share(film.frame_at(ends + 0.3), after) > 0.8
        # Half a second after the incoming photo lands, the ring has cleared the last stop.
        begins = _line_of(film, starts + 2.0)
        stops = _line_of(film, ends - 1.7) & whole
        assert (begins & was).sum() >= 0.9 * was.sum()
        assert stops.sum() > 1.2 * was.sum()
        was = stops
    # It stays a film of its photos.
    assert mapped < film.seconds / 2
    draws_what_it_says(film, ends - 1.8, 270)


def _line_of(film: FilmSlice, at: float) -> np.ndarray:
    x, y = line_on(film, at).astype(int).T
    drawn = np.zeros((720, 1280), bool)
    drawn[y, x] = True
    return drawn


@pytest.mark.feature("tracks.route-map")
@pytest.mark.parametrize(("seconds", "has_one"), [(60, True), (30, False)])
def test_a_film_of_an_asked_length_has_a_map_when_there_is_time_for_one(make, seconds, has_one):
    film, _, _ = make(
        race_files(),
        again=False,
        seconds=seconds,
        strict=True,
        pictures=AT_EITHER_END,
        effects=ONLY_A_MAP,
    )

    assert len(maps_of(film)) == has_one
    # Leave a beat for the cut at 100 bpm.
    assert film.seconds <= seconds + 0.6


@pytest.mark.feature("tracks.route-map")
def test_the_map_changes_no_shot_and_a_broken_file_or_privacy_mode_has_none(make):
    film, _, _ = make(race_files(), again=False)
    # Keep the recording in the control. Without it the cut can also include the rest of the day.
    plain, _, _ = make(
        race_files(),
        name="plain",
        again=False,
        effects="from immich_memories.analysis.dynamic import step\nstep._FIRST = ()\n",
    )
    broken, _, _ = make({"private-race.gpx": b"<gpx>"}, name="broken", again=False)
    private, _, _ = make(race_files(), "--privacy-mode", name="private", again=False)

    assert maps_of(film)
    assert not maps_of(plain)
    assert shots_of(film) == shots_of(plain)
    race = {picture.asset_id for picture in RACE}
    assert [key for key in shots_of(film) if key in race] == [
        key for key in shots_of(broken) if key in race
    ]
    assert set(shots_of(film)) <= COLOURS.keys()
    assert not maps_of(broken)
    assert not any(private.drawn(unit) for unit in maps_of(private))


@pytest.mark.feature("tracks.route-map")
def test_a_film_with_one_photo_of_the_outing_has_no_map(make):
    film, _, _ = make(race_files(), again=False, pictures=RACE[:1])

    # The others of that day are from elsewhere, hours later.
    assert [shot for shot in shots_of(film) if shot.startswith("race-")] == [RACE[0].asset_id]
    assert not maps_of(film)


@pytest.mark.feature("tracks.route-map")
def test_the_marker_stops_for_photos_the_film_left_out(make):
    # A crowd of pictures near the start leaves the map some the film has no room for.
    film, _, _ = make(
        race_files(), again=False, pictures=race_pictures(within=0.15), effects=ONLY_A_MAP
    )

    [unit] = maps_of(film)
    assert unit.extra and not set(unit.extra) & set(shots_of(film))
    starts = film.starts_at(unit)
    seen = np.array(
        [
            [colour_share(film.frame_at(starts + at / 5), key) for key in unit.extra]
            for at in range(10, int(film.seconds_of(unit) * 5) - 10)
        ]
    )
    # One after the other, and each long enough to be looked at.
    assert (seen > 0.12).sum(axis=1).max() == 1
    assert all(stands >= 2.3 for stands in (seen > 0.12).sum(axis=0) / 5)
