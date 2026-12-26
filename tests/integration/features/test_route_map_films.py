"""Films with a route map, from track files in the owner's folder to the finished file's frames.

A journey, two outings of a holiday and an event. Each film is checked by its pixels: the line
is the recording's course, every picture on it was taken there and that day, stands still long
enough to be looked at, and comes in on a beat of the song. Then it is rendered once more from
what was saved, and checked again.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
import yaml

from immich_memories.analysis.dynamic.cost import COSTS
from immich_memories.analysis.dynamic.units import Unit
from tests.e2e.fake_immich import FakeImmichServer
from tests.e2e.fake_library import Picture, household_people
from tests.features.cli_harness import OutboundTrap, UserHome
from tests.integration.features.film_slice import (
    FilmSlice,
    click_track,
    make_film,
    slice_library,
)
from tests.integration.features.real_editor import SERVED
from tests.integration.features.recordings import (
    CAPTIONED,
    HIGHLIGHT_DAYS,
    RACE_DAY,
    course_of,
    highlight_files,
    journey_files,
    lay,
    race_files,
    race_pictures,
)
from tests.integration.features.route_map_probe import (
    Position,
    are_at_their_places,
    frames,
    line_reaches,
    route_in,
    stands_still,
)

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own, with recordings")

_TRIP = (
    *("--memory-type", "trip", "--year", "2025", "--trip-index", "1"),
    *("--include-photos", "--resolution", "720p"),
)
# Frames before a map's end that no join to the next shot fades.
_BEFORE_ITS_END = 12
_RACE = race_pictures()
_PICTURES = SERVED | {picture.asset_id: picture for picture in _RACE}


@pytest.fixture
def make(tmp_path: Path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap):
    """The trip's film with these recordings in the owner's folder, its song's beats, and the
    same film rendered again."""

    def film(files: dict[str, bytes], *asked: str, more: tuple[Picture, ...] = (), child: str = ""):
        def prepare(home: UserHome) -> None:
            people = home.root / "household.yaml"
            people.write_text(yaml.safe_dump(household_people(lambda n: f"person-{n.lower()}")))
            assert home.run("people", "import", "--from", str(people)).returncode == 0
            lay(home, files)

        beats = click_track(tmp_path / "click.wav", 100, seconds=360.0)
        library = slice_library(tmp_path, fake_immich, more)
        with library as server:
            # Satellite tiles are off, as they ship: the trap would catch a request for one.
            made = make_film(
                tmp_path,
                server,
                *_TRIP,
                *asked,
                music=tmp_path / "click.wav",
                effects=child,
                env=outbound_trap.env(),
                prepare=prepare,
            )
            return made, beats, made.again()

    return film


def _maps(film: FilmSlice) -> list[Unit]:
    return [unit for unit in film.plan.units if unit.effect in COSTS]


def _routes(film: FilmSlice) -> dict[str, Any]:
    """What the run saved of the film's recordings: days and counts, no place."""
    return json.loads((Path(film.cut["__attempt_dir__"]) / "tracks.private.json").read_text())


def _check(film: FilmSlice, beats: Sequence[float], courses: dict[str, list[Position]]) -> None:
    """Every map of the plan is in the film, and shows what its recording and photos say."""
    maps = _maps(film)
    assert "effects are left out" not in film.result.output, film.result.explain()
    starts = [film.starts_at(unit) for unit in maps]
    assert starts == sorted(starts)
    days = [unit.options["day"] for unit in maps]
    assert days == sorted(days)
    for unit, start, day in zip(maps, starts, days, strict=True):
        names = [row.asset_id for row in unit.pictures]
        assert {_PICTURES[name].day for name in names} == {day}
        enters = film.enters_at(unit)
        for name, at in zip(names, enters, strict=True):
            assert min(abs(at - beat) for beat in beats) < 0.1, (day, name)
        # Each comes in at its moment, and none before.
        ends = start + film.seconds_of(unit)
        shown = frames(film.film, start, ends - start)
        for name, at in zip(names, enters, strict=True):
            # Two seconds, less the one frame of ten a second that may miss either end.
            assert stands_still(shown, name) >= 1.9, (day, name)
            # The marker rode there first: its line is behind it while the picture stands.
            standing = shown[round((at - start + 1.5) * 10)]
            assert line_reaches(standing, _position(name), courses[day]), (day, name)
            before = shown[: max(0, round((at - start - 0.4) * 10))]
            assert stands_still(before, name) == 0, (day, name)
        # It ends on the whole route, with each picture small beside its place.
        last = shown[-_BEFORE_ITS_END]
        closes = unit.options["closes"]
        kept = [row["day"] for row in _routes(film)["days"]] if closes else [day]
        course = [at for each in kept for at in courses[each]]
        route = route_in(last, course, colours=6 if closes else 1)
        assert route.is_the_course, (day, route)
        taken = {name: _position(name) for name in names}
        assert are_at_their_places(last, route, course, taken), day


def _position(asset_id: str) -> Position:
    place = _PICTURES[asset_id].place
    assert place is not None
    return place.latitude, place.longitude


@pytest.mark.feature("tracks.route-map")
def test_a_journey_is_told_on_its_maps_and_keeps_its_shots_and_its_length(make):
    files = journey_files()
    film, beats, again = make(files)

    maps = _maps(film)
    # The start and the arrival; a day between them only when 8% more film leaves it its time.
    assert len(maps) >= 2, film.result.explain()
    days = [day["day"] for day in _routes(film)["days"]]
    # The arrival closes on the whole journey, and the start has its map.
    assert [unit.options["closes"] for unit in maps] == [*[False] * (len(maps) - 1), True]
    assert (maps[0].options["day"], maps[-1].options["day"]) == (days[0], days[-1])
    # The photos on the maps are the film's own shots, which moved there.
    shots = {row["asset_id"] for row in film.cut["carriers"]}
    assert {row.asset_id for unit in maps for row in unit.pictures} <= shots
    for made in (film, again):
        _check(made, beats, course_of(files))


@pytest.mark.feature("tracks.route-map")
def test_a_holiday_gets_a_map_of_an_outing_and_no_more(make):
    files = highlight_files()
    film, beats, again = make(files)

    days = [unit.options["day"] for unit in _maps(film)]
    assert days and set(days) <= set(HIGHLIGHT_DAYS), film.result.explain()
    for made in (film, again):
        _check(made, beats, course_of(files))


@pytest.mark.feature("tracks.route-map")
def test_an_event_is_told_by_the_pictures_along_its_course(make):
    files = race_files()
    # Nothing of the day may move, so the map's whole time is extra: 8% of a film this long has
    # room for three pictures.
    film, beats, again = make(files, "--duration", "270", more=_RACE, child=CAPTIONED)

    [race] = _maps(film)
    assert race.options["day"] == RACE_DAY
    # Pictures the film had left out, each checked like any other before it came in.
    vetted = {row["asset_id"] for row in film.cut["group_material"]["extras"]}
    assert race.extra and set(race.extra) <= vetted
    told = [_PICTURES[row.asset_id].caption for row in race.pictures]
    for moment in ("start line", "on the road", "finish line"):
        assert any(moment in caption for caption in told), told
    for made in (film, again):
        _check(made, beats, course_of(files))
