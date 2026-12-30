"""A route map as the film gets it: held still until the beat is known, and on plain paper where its
ground can't be had."""

from __future__ import annotations

import subprocess
from dataclasses import replace

import numpy as np
import pytest

from immich_memories import generate_route_map
from immich_memories.config.loader import Config
from immich_memories.generate import GenerationParams
from immich_memories.generate_dynamic import _DRAWERS, Studio, UnitLengths, UnitToDraw, _Source
from immich_memories.generate_route_map import draw_route_map
from immich_memories.processing.assembly_config import (
    AssemblyClip,
    AssemblySettings,
    standalone_assembly_encoding_plan,
)
from immich_memories.processing.beat_layout import drawn_in_full
from immich_memories.processing.unit_moments import UnitMoments
from immich_memories.route_map.course import Course, Plane
from immich_memories.titles.map_colours import MapInk
from immich_memories.titles.map_look import BLUE
from immich_memories.tracks.routes import RoutePlace
from tests.route_map.scenes import on_even_ground
from tests.route_map.test_sources import World, _store
from tests.test_route_passages import SHARES, film_of, outing, planned

SIZE = (640, 360)


@pytest.fixture(autouse=True)
def inks(monkeypatch) -> list[MapInk]:
    """What each map was drawn in: it follows from the film's look and the ground."""
    render, used = generate_route_map.render_route, []

    def rendered(painter, *args, **named):
        used.append(painter._ink)
        render(painter, *args, **named)

    monkeypatch.setattr(generate_route_map, "render_route", rendered)
    return used


@pytest.fixture
def studio(tmp_path, monkeypatch):
    # WHY: which day it is and the film's size are read from a finished cut, tested elsewhere.
    monkeypatch.setattr(generate_route_map, "_day_of", lambda *_: outing(5, SHARES))
    monkeypatch.setattr(generate_route_map, "detect_photo_resolution", lambda _params: SIZE)
    config = Config()
    config.network.map_tiles = True
    params = GenerationParams(clips=[], output_path=tmp_path / "film.mp4", config=config)
    settings = AssemblySettings(encoding_plan=standalone_assembly_encoding_plan(28))
    return Studio(params, settings, tmp_path, {})


@pytest.fixture
def ground(monkeypatch):
    """A country under every map, without a host."""
    # WHY: it would open a connection.
    monkeypatch.setattr(
        generate_route_map,
        "mapped_country",
        lambda _plane, course, ride, *_, **_named: on_even_ground(course, ride),
    )


def _asked(*, sketch: bool) -> UnitToDraw:
    [unit] = planned(outing(5, SHARES))
    return UnitToDraw(unit, 11.0, (), None, sketch)


def _frames(clip) -> np.ndarray:
    raw = subprocess.run(  # noqa: S603 -- fixed ffmpeg argv
        ["ffmpeg", "-v", "error", "-i", str(clip.path)]
        + ["-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        capture_output=True,
        check=True,
    ).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, SIZE[1], SIZE[0], 3).astype(int)


def _near(frame, colour) -> np.ndarray:
    return np.abs(frame - colour).max(axis=2) < 45


def _is_a_whole_map(frame, ink) -> bool:
    """The line runs over it, words stand in one of its corners, and all around is ground."""
    inked = _near(frame, ink.line) | _near(frame, ink.letters)
    corners = [inked[y : y + 100, x : x + 200] for y in (10, 250) for x in (10, 430)]
    return bool(inked.sum() > 300 and max(part.sum() for part in corners) > 60 and frame.std() > 1)


@pytest.mark.usefixtures("ground")
def test_the_sketch_is_the_finished_map_held_still(studio, inks):
    clip = draw_route_map(_asked(sketch=True), (), studio)

    frames = _frames(clip)
    assert clip.sketch and len(frames) == 330
    assert _is_a_whole_map(frames[90], inks[-1])
    assert np.abs(frames[5] - frames[-1]).mean() < 1.5
    # The next shot opens where the marker stands, all the while.
    [spot] = set(clip.drawn_join.options["spots"])
    x, y = (round(share * side) for share, side in zip(spot, SIZE, strict=True))
    assert _near(frames[90][y - 3 : y + 4, x - 3 : x + 4], inks[-1].line).any()


@pytest.mark.usefixtures("ground")
def test_a_map_moves_and_its_way_grows(studio, inks):
    clip = draw_route_map(_asked(sketch=False), (), studio)

    frames = _frames(clip)
    assert not clip.sketch and len(frames) == 330
    assert np.abs(frames[60] - frames[120]).mean() > 1
    assert _is_a_whole_map(frames[200], inks[-1])


@pytest.mark.parametrize("sketch", [True, False])
@pytest.mark.parametrize("allowed", [True, False])
def test_without_its_ground_the_same_map_is_on_plain_paper(
    studio, inks, monkeypatch, sketch, allowed
):
    def asks(*_args, **_named):
        assert allowed, "somebody was asked for the ground"

    # WHY: it would open a connection.
    monkeypatch.setattr(generate_route_map, "mapped_country", asks)
    studio.params.config.network.map_tiles = allowed

    frames = _frames(draw_route_map(_asked(sketch=sketch), (), studio))

    assert _is_a_whole_map(frames[200], inks[-1])
    # Around the way and its words there is paper, one even colour of it into the frame's corners.
    paper = np.abs(frames[200] - BLUE.paper).max(axis=2) < 6
    assert paper.mean() > 0.8
    assert paper[[0, 0, -1, -1], [0, -1, 0, -1]].all()


STONES = {"word": "cobbles", "share": 0.2, "stretches": [[0.0, 4e9]]}


def _telling(whole: bool, surface=STONES) -> UnitToDraw:
    asked = _asked(sketch=False)
    options = {**asked.unit.options, "whole": whole, "surface": surface}
    return replace(asked, unit=replace(asked.unit, options=options), seconds=8.5)


@pytest.mark.usefixtures("ground")
def test_a_map_in_between_marks_what_it_tells_and_shows_no_totals(studio, inks):
    frames = _frames(draw_route_map(_telling(whole=False), (), studio))

    assert len(frames) == 255
    still = frames[170]
    assert _is_a_whole_map(still, inks[-1])
    day = outing(5, SHARES)
    course = Course.of([day.pieces[0].line], Plane.around([day.pieces[0].line]))
    said = generate_route_map._said(day, course, _telling(whole=False).unit.options, "en")
    assert said.totals == ("11 km of cobbles",) and said.marked


@pytest.mark.usefixtures("ground")
def test_a_map_in_between_with_nothing_to_say_is_not_drawn(studio, inks):
    wordless = STONES | {"word": "chocolate"}

    with pytest.raises(ValueError, match="nothing to say"):
        draw_route_map(_telling(whole=False, surface=wordless), (), studio)
    # The whole route has its totals, and no mark nobody explains.
    clip = draw_route_map(_telling(whole=True, surface=wordless), (), studio)
    assert _is_a_whole_map(_frames(clip)[200], inks[-1])


@pytest.mark.usefixtures("ground")
def test_the_whole_route_names_the_places_where_they_are_and_none_it_does_not_know(
    studio, monkeypatch
):
    painters, render = [], generate_route_map.render_route

    def rendered(painter, *args, **named):
        painters.append(painter)
        render(painter, *args, **named)

    monkeypatch.setattr(generate_route_map, "render_route", rendered)
    day = outing(5, SHARES)
    first, second, third = sorted(day.pictures, key=lambda picture: picture.at)[:3]
    line = day.pieces[0].line
    # The village is beside the way, a good way on from where its name's first picture was taken.
    there = len(line.times) // 2
    village = RoutePlace(
        float(line.latitudes[there]), float(line.longitudes[there]) + 0.02, (first.asset_id,)
    )
    monkeypatch.setattr(generate_route_map, "_day_of", lambda *_: replace(day, places=(village,)))
    names = {
        first.asset_id: "Hillfoot, Nowhere",
        second.asset_id: "Lakeside, Nowhere",
        third.asset_id: "Lakeside, Nowhere",
    }

    clip = draw_route_map(_asked(sketch=False), (), replace(studio, names=names))

    [painter] = painters
    assert painter.ride.along[0] == 0.0
    assert painter.ride.rests == pytest.approx(9.0)
    # Only the picture after the map was taken where the map shows it.
    assert clip.entered_by is None and clip.drawn_join is not None
    course = painter.ride.course
    x, y = Plane.around([line]).metres(village.latitude, village.longitude)
    [place] = painter._said.places
    assert (place.name, place.x, place.y) == ("Hillfoot", pytest.approx(x), pytest.approx(y))
    away = np.hypot(course.x - x, course.y - y)
    assert place.comes == course.along[away.argmin()] > course.along_at(first.at) + 1000


@pytest.mark.usefixtures("ground")
@pytest.mark.parametrize(
    "last",
    [0.55, 0.9, 0.995],
    ids=["half-way", "later on", "at the finish"],
)
def test_the_whole_route_is_drawn_to_its_end_wherever_the_photo_was_taken(
    studio, monkeypatch, last
):
    painters, render = [], generate_route_map.render_route
    monkeypatch.setattr(
        generate_route_map,
        "render_route",
        lambda painter, *args, **named: (painters.append(painter), render(painter, *args, **named)),
    )
    day = outing(5, {"a": 0.2, "b": last})
    line = day.pieces[0].line
    village = RoutePlace(float(line.latitudes[-1]), float(line.longitudes[-1]), ("b",))
    monkeypatch.setattr(generate_route_map, "_day_of", lambda *_: replace(day, places=(village,)))
    [unit] = planned(day, film_of(("a", "b")))

    clip = draw_route_map(
        UnitToDraw(unit, 11.0, (), None, False), (), replace(studio, names={"b": "Farend, Nowhere"})
    )

    [painter] = painters
    ride, taken = painter.ride, painter.ride.course.along_at(day.pictures[1].at)
    # The figures are the day's, and so is the line beside them.
    assert ride.course.length == pytest.approx(day.metres, rel=0.01)
    assert ride.along[-1] == pytest.approx(ride.course.length)
    assert painter._said.totals[0] == "57 km"
    assert [place.name for place in painter._said.places] == ["Farend"]
    # The photo opens from where it was taken, on the way already ridden.
    at, _ = painter._placed(painter._lens(len(painter) - 1), np.array([taken]))
    spot = np.array(clip.drawn_join.options["spots"][-1]) * SIZE
    assert spot == pytest.approx(at[0], abs=1)


def _drawn_for_the_film(studio, tmp_path, units, world, monkeypatch, *, after_first=lambda: None):
    """The maps drawn once the beat is known, each with whether it lies on the hosts' ground."""
    render, real = generate_route_map.render_route, []

    def rendered(painter, *args, **named):
        real.append("ESA" in painter._said.credit)
        render(painter, *args, **named)
        after_first()

    monkeypatch.setattr(generate_route_map, "render_route", rendered)
    # WHY: the hosts are other people's; the store is the app's own around them.
    monkeypatch.setattr(
        "immich_memories.route_map.country.GroundStore", lambda folder: _store(folder, world)
    )
    monkeypatch.setattr(generate_route_map, "ground_folder", lambda _config: tmp_path / "ground")
    near = AssemblyClip(tmp_path / "a.mp4", 4.0, asset_id="a", is_photo=True)
    lengths = UnitLengths(studio, _DRAWERS, {unit.key: _Source(unit, (), near) for unit in units})
    settings = replace(studio.settings, unit_lengths=lengths)
    sketches = [
        AssemblyClip(tmp_path / "s.mp4", 5.0, asset_id=unit.key, moments=UnitMoments(), sketch=True)
        for unit in units
    ]
    drawn_in_full(sketches, settings)
    return real


def _two_maps():
    """One over the start of the day, one over its end."""
    unit = _telling(whole=False).unit
    return [
        replace(unit, beside=beside, options={**unit.options, "starts": since, "ends": until})
        for beside, (since, until) in zip((("a", "b"), ("f", "g")), _ENDS_OF_THE_DAY, strict=True)
    ]


def _times(since, until):
    line = outing(5, SHARES).pieces[0].line
    begin, length = line.start, line.end - line.start
    return begin + since * length, begin + until * length


_ENDS_OF_THE_DAY = (_times(0.0, 0.2), _times(0.8, 1.0))


def test_a_host_that_stops_after_the_first_map_changes_none(studio, tmp_path, monkeypatch):
    world = World()

    def stops():
        world._fails = ("https",)

    real = _drawn_for_the_film(studio, tmp_path, _two_maps(), world, monkeypatch, after_first=stops)

    assert real == [True, True]


def test_ground_missing_under_one_map_puts_all_of_them_on_paper_and_leaves_the_host_alone(
    studio, tmp_path, monkeypatch, caplog
):
    first, second = _two_maps()
    known = World()
    assert _drawn_for_the_film(studio, tmp_path, [first], known, monkeypatch) == [True]
    broken = World(fails=("https",))

    real = _drawn_for_the_film(studio, tmp_path, [first, second], broken, monkeypatch)

    assert real == [False, False]
    assert caplog.text.count("draws its route maps on plain paper") == 1
    asked = len(broken.asked)
    assert asked
    # The next film doesn't wait for that host again.
    assert _drawn_for_the_film(studio, tmp_path, [second], broken, monkeypatch) == [False]
    assert len(broken.asked) == asked
