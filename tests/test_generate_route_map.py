"""A route map as the film gets it: held still until the beat is known, and on plain paper where its
ground can't be had."""

from __future__ import annotations

import contextlib
import subprocess
from dataclasses import replace
from itertools import pairwise

import numpy as np
import pytest
from PIL import Image

from immich_memories import generate_route_map
from immich_memories.analysis.dynamic.timing import PLANNED_BEAT_SECONDS
from immich_memories.analysis.dynamic.units import Picture
from immich_memories.config.loader import Config
from immich_memories.generate import GenerationParams
from immich_memories.generate_dynamic import (
    _DRAWERS,
    SourceMissing,
    Studio,
    UnitLengths,
    UnitToDraw,
    _Source,
)
from immich_memories.generate_extra_pictures import PictureFile
from immich_memories.generate_route_map import draw_route_map
from immich_memories.processing.assembly_config import (
    AssemblyClip,
    AssemblySettings,
    standalone_assembly_encoding_plan,
)
from immich_memories.processing.beat_layout import drawn_in_full
from immich_memories.processing.unit_moments import UnitMoments
from immich_memories.route_map.course import Course, Plane
from immich_memories.route_map.pace import MAP_SECONDS, READ_SECONDS, SHORTEST_SECONDS, WAIT_SECONDS
from immich_memories.route_map.painter import Place
from immich_memories.titles.map_colours import MapInk
from immich_memories.titles.map_look import BLUE
from immich_memories.tracks.measuring import Source
from immich_memories.tracks.routes import RoutePlace
from tests.route_map.scenes import on_even_ground
from tests.route_map.test_sources import World, _store
from tests.test_route_passages import SHARES, film_of, outing, planned, road, videos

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


@pytest.mark.usefixtures("ground")
@pytest.mark.parametrize(("lands", "opens"), [(False, False), (False, True), (True, False)])
def test_a_whole_route_cuts_plainly_on_each_unplaced_side(studio, inks, lands, opens):
    asked = _asked(sketch=False)
    options = dict(asked.unit.options)
    if not lands:
        options["starts"] = None
    if not opens:
        options["ends"] = None
    unit = replace(asked.unit, options=options)

    clip = draw_route_map(replace(asked, unit=unit), (), studio)

    assert (clip.entered_by is not None) is lands
    assert (clip.drawn_join is not None) is opens
    assert _is_a_whole_map(_frames(clip)[200], inks[-1])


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


def _telling(surface=STONES) -> UnitToDraw:
    asked = _asked(sketch=False)
    options = {**asked.unit.options, "surface": surface}
    return replace(asked, unit=replace(asked.unit, options=options))


def _mountain():
    """Up for the first half of the way and down again, of a sure length."""
    day = replace(outing(5, SHARES), length_by=Source.DEVICE)
    [piece] = day.pieces
    share = piece.line.along() / piece.line.metres
    up = 200.0 + 1_500 * np.interp(share, [0, 0.5, 1], [0, 1, 0])
    return replace(day, pieces=(replace(piece, line=replace(piece.line, altitudes=up)),))


def test_one_map_tells_of_the_ground_and_of_the_climb_and_of_no_more_than_can_be_read():
    day = _mountain()
    course = Course.of([day.pieces[0].line], Plane.around([day.pieces[0].line]))

    def told(*surfaces):
        options = dict(zip(("surface", "second_surface"), surfaces, strict=False))
        return generate_route_map._said(day, course, options, "en")

    assert {place.name.split(" ")[0] for place in told().places} == {"Climb", "Descent"}
    one, two = told(STONES), told(STONES, STONES | {"word": "gravel"})
    assert "cobbles" in " ".join(row.total for row in one.rows)
    assert (len(one.places), len(two.places)) == (2, 1)


@pytest.mark.usefixtures("ground")
def test_a_ground_without_a_word_is_not_marked(studio, inks):
    wordless = STONES | {"word": "chocolate"}
    day = outing(5, SHARES)
    course = Course.of([day.pieces[0].line], Plane.around([day.pieces[0].line]))

    assert not generate_route_map._said(day, course, {"surface": wordless}, "en").marked
    clip = draw_route_map(_telling(wordless), (), studio)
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

    asked = _asked(sketch=False)
    still = replace(asked.unit, options={**asked.unit.options, "follows": False})
    clip = draw_route_map(replace(asked, unit=still), (), replace(studio, names=names))

    [painter] = painters
    assert painter.ride.along[0] == 0.0
    assert painter.ride.rests == pytest.approx(9.0)
    course = painter.ride.course
    # The picture before the map goes to where it was taken, the one after it comes from there.
    for join, taken in (
        (clip.entered_by, asked.unit.options["starts"]),
        (clip.drawn_join, asked.unit.options["ends"]),
    ):
        at, _ = painter._placed(painter._lens(0), np.array([course.along_at(taken)]))
        assert np.array(join.options["spots"][0]) * SIZE == pytest.approx(at[0], abs=1)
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
    assert painter._said.rows[0].total == "57 km"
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
    monkeypatch.setattr(generate_route_map, "_day_of", _somewhere_else)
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
    """One of a day, one of the next, somewhere else."""
    unit = _telling().unit
    return [
        replace(unit, beside=beside, options={**unit.options, "day": day})
        for beside, day in zip((("a", "b"), ("f", "g")), _TWO_DAYS, strict=True)
    ]


_TWO_DAYS = ("2024-05-04", "2024-05-05")


def _somewhere_else(_params, wanted: str):
    day = outing(5, SHARES)
    [piece] = day.pieces
    north = piece.line.latitudes + 0.6 * _TWO_DAYS.index(wanted)
    return replace(day, pieces=(replace(piece, line=replace(piece.line, latitudes=north)),))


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


def _with_pictures(studio, tmp_path, *sizes):
    """A map that stops for a pink picture of each of these sizes, and the studio with the files."""
    files, rows = {}, []
    for number, size in enumerate(sizes):
        path = tmp_path / f"pink-{number}.png"
        Image.new("RGB", size, (240, 20, 200)).save(path)
        files[f"pink-{number}"] = PictureFile(None, path)
        at = {"at": outing(5, {"x": 0.3 + 0.3 * number}).pictures[0].at}
        rows.append(Picture(f"pink-{number}", "extra", options=at))
    asked = _asked(sketch=False)
    unit = replace(asked.unit, pictures=tuple(rows))
    seconds = SHORTEST_SECONDS + len(sizes) * WAIT_SECONDS
    return replace(asked, unit=unit, seconds=seconds), replace(studio, pictures=files)


def _pink(clip):
    return (np.abs(_frames(clip) - (240, 20, 200)).max(axis=3) < 40).mean(axis=(1, 2))


@pytest.mark.usefixtures("ground")
def test_the_marker_stops_for_each_picture_in_turn(studio, tmp_path):
    asked, files = _with_pictures(studio, tmp_path, (900, 600), (600, 900))
    clip = draw_route_map(asked, (), files)
    seen = _pink(clip) > 0.05
    assert np.count_nonzero(np.diff(seen.astype(int)) == 1) == 2
    assert seen.sum() / 30 > 2 * 2.5


@pytest.mark.usefixtures("ground")
def test_a_picture_without_room_or_a_file_is_asked_back(studio, tmp_path):
    asked, files = _with_pictures(studio, tmp_path, (900, 600), (3000, 300))
    with pytest.raises(SourceMissing) as lost:
        draw_route_map(asked, (), files)
    assert lost.value.asset_ids == {"pink-1"}
    with pytest.raises(SourceMissing) as lost:
        draw_route_map(asked, (), studio)
    assert lost.value.asset_ids == {"pink-0"}


def test_a_sector_needs_cobbles_at_the_crossing(monkeypatch):
    from immich_memories.route_map.named_ways import Passed

    day = outing(5, SHARES)
    line = day.pieces[0].line
    course = Course.of([line], Plane.around([line]))
    sector = Passed(frozenset({"cobbles"}), "Stones", course.length / 2, None)
    # WHY: put the gazetteer's single point at a crossing on the synthetic ride.
    monkeypatch.setattr(generate_route_map, "passed_on", lambda *_: [sector])

    def named(*roads):
        [unit] = planned(day, roads=roads)
        said = generate_route_map._said(day, course, unit.options, "en")
        return sector.name in {place.name for place in said.places}

    assert not named(road(day, 0.4, 0.6, "gravel"))
    assert named(road(day, 0.4, 0.6, "sett"))
    assert not named()
    assert not named(road(day, 0.1, 0.3, "gravel"))
    assert not named(road(day, 0.1, 0.3, "sett"))


def test_one_label_goes_to_the_cobbles_before_an_unnamed_effort(monkeypatch):
    from immich_memories.route_map.grounds import Mark
    from immich_memories.route_map.highlights import Highlight
    from immich_memories.route_map.named_ways import Passed
    from immich_memories.route_map.series import Measured
    from immich_memories.route_map.totals import Ground

    day = outing(5, SHARES)
    lines = [piece.line for piece in day.pieces]
    course = Course.of(lines, Plane.around(lines))
    sector = Passed(frozenset({"cobbles"}), "Stones", 1000, None)
    # WHY: isolate the last label slot from the gazetteer and effort detector.
    monkeypatch.setattr(generate_route_map, "passed_on", lambda *_: [sector])

    effort = Highlight(Measured.SPEED, 2000, 3000, 1, 10)
    monkeypatch.setattr(generate_route_map, "parts_of", lambda *_: [(effort, "Fast")])

    stones = Ground("cobbles", 0.2, [Mark(500, 1500)])
    [place] = generate_route_map._named_parts(day, course, "en", 1, [stones])
    assert place.name == "Stones"


@pytest.mark.usefixtures("ground")
def test_a_long_map_waits_for_what_is_told_only_when_there_is_time(monkeypatch, studio):
    rides = []
    draws = generate_route_map.render_route

    def drawn(painter, *args, **named):
        rides.append(painter)
        draws(painter, *args, **named)

    monkeypatch.setattr(generate_route_map, "render_route", drawn)
    line = [piece.line for piece in outing(5, SHARES).pieces]
    x, y = Course.of(line, Plane.around(line)).at(1000.0)
    told = Place("A climb", 1000.0, float(x), float(y))
    # WHY: what a way tells of is found, and tested, elsewhere.
    monkeypatch.setattr(generate_route_map, "_named_parts", lambda *_: [told])
    asked = _asked(sketch=True)
    asked = replace(
        asked, unit=replace(asked.unit, options=asked.unit.options | {"follows": False})
    )
    for seconds in (SHORTEST_SECONDS, MAP_SECONDS, MAP_SECONDS + READ_SECONDS - 0.2):
        draw_route_map(replace(asked, seconds=seconds), (), studio)
    assert [len(each.ride.moment.waits) for each in rides] == [0, 0, 1]


@pytest.mark.usefixtures("ground")
def test_a_map_that_comes_back_goes_on_with_the_same_camera_from_where_it_stopped(
    monkeypatch, studio
):
    drawn, prepared = [], []
    prepares = generate_route_map.mapped_country
    monkeypatch.setattr(
        generate_route_map,
        "mapped_country",
        lambda *args, **named: prepared.append(1) or prepares(*args, **named),
    )
    monkeypatch.setattr(
        generate_route_map,
        "render_route",
        lambda painter, *_args, **_named: drawn.append(painter),
    )
    cut = videos(film_of(others=6))
    pieces = planned(outing(5, SHARES), cut, core=False, one_event=True, automatic=True)
    assert len(pieces) > 2
    for unit in pieces:
        seconds = unit.beats * PLANNED_BEAT_SECONDS
        # WHY: nothing is written, so what follows the drawing has no file to read.
        with contextlib.suppress(OSError):
            draw_route_map(UnitToDraw(unit, seconds, (), None, False), (), studio)
        assert len(studio.ground) == (unit is not pieces[-1])

    # Its ground is prepared once.
    assert len(prepared) == 1
    # Drawing asks again without the names there is no room for: the last one is what is shown.
    shown = list({painter.ride.moment.starts: painter for painter in drawn}.values())
    assert len(shown) == len(pieces)
    assert len({pose for one in shown for pose in one.ride.poses}) == 1
    for one, two in pairwise(shown):
        assert one.ride.along[-1] == pytest.approx(two.ride.along[0], abs=1)
        # The next shot opens on the way that is drawn already.
        assert one.ride.moment.opens <= one.ride.along[-1] + 1
    assert shown[0].ride.along[0] == 0
    assert shown[-1].ride.along[-1] == pytest.approx(shown[-1].ride.course.length)

    totals = [line.words for line in shown[-1]._block.totals()]
    for one in shown[:-1]:
        # Totals wait until the finish. Every piece tells the same measures as the last.
        assert not [
            line.words
            for line, share in one._words_at(len(one) - 40)
            if line.words in totals and share
        ]
        assert one._said.goes_on
        assert [line.words for line in one._block.totals()] == totals
    assert not shown[-1]._said.goes_on


def _piece(number: int, *, seed: int | None = None) -> UnitToDraw:
    cut = videos(film_of(others=6))
    unit = planned(outing(5, SHARES), cut, core=False, one_event=True, automatic=True)[number]
    if seed is not None:
        unit = replace(unit, options={**unit.options, "seed": seed})
    return UnitToDraw(unit, unit.beats * PLANNED_BEAT_SECONDS, (), None, False)


def _painted(studio, asked, ground, day=None):
    day = day or outing(5, SHARES)
    return generate_route_map._painter(day, asked, studio.params, {}, ground=ground)


@pytest.mark.usefixtures("ground")
def test_each_return_to_the_map_keeps_distance_power_and_a_continuous_speed_curve(studio):
    day = outing(5, SHARES)
    [piece] = day.pieces
    line = piece.line
    # A steady first half and a slightly faster second half, with quite different efforts.
    fraction = line.along() / line.metres
    times = line.start + (line.end - line.start) * np.interp(fraction, [0, 0.5, 1], [0, 0.54, 1])
    flat = replace(
        line,
        times=times,
        altitudes=np.zeros(len(line)),
        powers=np.where(fraction < 0.5, 100.0, 250.0),
    )
    day = replace(day, pieces=(replace(piece, line=flat),), climb=0)
    for position in (0, 1, -1):
        one = _painted(studio, _piece(position), {}, day)
        middle = len(one) // 2
        words = [line.words for line, share in one._words_at(middle) if share]
        assert [word.split()[-1] for word in words] == ["km", "W", "km/h"]
        assert not any(row.graph and row.graph.bars for row in one._said.rows)


@pytest.mark.usefixtures("ground")
def test_a_kept_ground_gives_the_same_picture_as_a_fresh_one(studio):
    kept: dict = {}
    first = _painted(studio, _piece(0), kept)
    again, fresh = _painted(studio, _piece(1), kept), _painted(studio, _piece(1), {})

    assert again._terrain is first._terrain and fresh._terrain is not first._terrain
    for number in (0, len(again) // 2, len(again) - 1):
        assert np.array_equal(again.frame(number), fresh.frame(number))


@pytest.mark.usefixtures("ground")
def test_another_outing_or_another_camera_never_gets_the_kept_ground(studio, monkeypatch):
    def after_the_first(asked, day=None):
        kept: dict = {}
        first = _painted(studio, _piece(0), kept)
        return first, _painted(studio, asked, kept, day)

    first, other_seed = after_the_first(_piece(1, seed=4321))
    assert other_seed._terrain is not first._terrain

    elsewhere = _piece(1)
    elsewhere = replace(
        elsewhere,
        unit=replace(elsewhere.unit, options={**elsewhere.unit.options, "day": "2024-05-05"}),
    )
    first, other_day = after_the_first(elsewhere)
    assert other_day._terrain is not first._terrain

    # The same map by name, but not the same view: the way is another one.
    day = outing(5, SHARES)
    [ridden] = day.pieces
    half = ridden.line.part(slice(0, len(ridden.line) // 2))
    first, other_way = after_the_first(
        _piece(0), replace(day, pieces=(replace(ridden, line=half),))
    )
    assert other_way._terrain is not first._terrain


@pytest.mark.usefixtures("ground")
def test_the_ground_is_let_go_when_the_last_piece_fails(monkeypatch, studio):
    draw_route_map(_piece(0), (), studio)
    assert studio.ground

    def lost(*_):
        raise SourceMissing("a-picture-nobody-has")

    monkeypatch.setattr(generate_route_map, "_pictures", lost)
    with pytest.raises(SourceMissing):
        draw_route_map(_piece(-1), (), studio)
    assert not studio.ground


def test_a_label_at_a_piece_boundary_is_read_once_within_the_original_length():
    from immich_memories.route_map.painter import Said

    day = _mountain()
    line = day.pieces[0].line
    course = Course.of([line], Plane.around([line]))
    end = course.length / 2
    said = Said(places=[Place("Rock", end, *course.at(end))])
    assert not generate_route_map._read(said, course, 2, {}, (), (end, course.length))
    [wait] = generate_route_map._read(said, course, 2, {}, (), (0, end))
    assert wait.metre == end
    assert generate_route_map._reading_time(course, said, 0, end, 9, []) == READ_SECONDS
    assert generate_route_map._reading_time(course, said, 0, end, 9, [wait]) == 0
    assert generate_route_map._reading_time(course, said, end, course.length, 9, []) == 0
