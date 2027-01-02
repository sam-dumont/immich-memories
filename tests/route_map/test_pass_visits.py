"""A pass reached on the way down is a place, without a climb to describe."""

from dataclasses import replace

import pytest

from immich_memories.generate_route_map import _named_parts
from immich_memories.route_map.named_ways import Passed
from immich_memories.route_map.names_on_route import names_on_route
from immich_memories.tracks.routes import RoutePiece, TrackPart
from immich_memories.tracks.rules import SportFamily
from tests.route_map.test_named_ways import way
from tests.route_map.test_totals import DAY


def _walk(at=(0, 1), heights=(900, 300)):
    course, [line] = way((0, -30), at, heights)
    piece = RoutePiece(DAY.day, line, TrackPart("t", 0.0, line.start, line.end))
    day = replace(DAY, pieces=(piece,), sport=SportFamily.FOOT, metres=course.length)
    return day, course


PASS = Passed(frozenset({"pass"}), "Lower saddle", 18000, 360, away=3, links=25)


def test_a_pass_visited_after_two_climbs_keeps_both_and_has_no_grade_of_its_own():
    day, course = _walk((0, 0.25, 0.5, 0.75, 1), (300, 900, 300, 900, 300))
    earlier = [
        Passed(frozenset({"pass"}), "First saddle", 5000, 900),
        Passed(frozenset({"pass"}), "Second saddle", 15000, 900),
    ]
    visit = PASS._replace(height=540)
    found = names_on_route(day, course, "en", [*earlier, visit], [], [])
    assert [climb.name for climb in found.climbs] == [point.name for point in earlier]
    first, second, last = _named_parts(day, course, "en", 3, [], found)
    assert {first.part.name, second.part.name} == {point.name for point in earlier}
    assert last.part is None
    assert last.on_route and all(p.comes == visit.along for p in last.others)
    assert (last.name, last.comes) == (visit.name, visit.along)
    assert _named_parts(day, course, "en", 2, [], found) == [first, second]


def test_a_pass_on_a_descent_is_named_once_despite_an_alias_and_a_return_visit():
    day, course = _walk()
    alias = PASS._replace(name="Other spelling", along=17950, links=0)
    again = PASS._replace(along=18300, height=350, away=4)
    found = names_on_route(day, course, "en", [alias, PASS, again], [], [])
    assert not found.climbs
    [label] = _named_parts(day, course, "en", 3, [], found)
    assert (label.name, label.comes, label.part) == (PASS.name, PASS.along, None)


@pytest.mark.parametrize(
    "point",
    [
        PASS._replace(rough=True),
        PASS._replace(away=21),
        PASS._replace(height=500),
        PASS._replace(height=None),
        PASS._replace(kinds=frozenset({"mountain"})),
    ],
)
def test_a_visit_needs_a_precise_pass_and_matching_height(point):
    day, course = _walk()
    found = names_on_route(day, course, "en", [point], [], [])
    assert all(p.name != point.name for p in _named_parts(day, course, "en", 3, [], found))


def test_neither_of_two_equally_likely_names_is_a_safe_visit():
    day, course = _walk()
    other = PASS._replace(name="Another saddle", along=17950)
    found = names_on_route(day, course, "en", [other, PASS], [], [])
    assert not _named_parts(day, course, "en", 3, [], found)


def test_an_interpolated_height_in_a_recording_gap_cannot_confirm_a_pass():
    day, course = _walk()
    course = replace(course, height_gaps=((17950, 18050),))
    found = names_on_route(day, course, "en", [PASS], [], [])
    assert not _named_parts(day, course, "en", 3, [], found)


def _three_passes():
    day, course = _walk((0, 0.15, 0.3, 0.45, 0.6, 0.75, 1), (300, 900, 300, 900, 300, 900, 300))
    points = [
        Passed(frozenset({"pass"}), name, at, 900)
        for name, at in zip(("West", "Middle", "East"), (3000, 9000, 15000), strict=True)
    ]
    return day, course, [*points, PASS._replace(height=540)]


def test_a_surface_does_not_cost_a_three_pass_hike_a_name(monkeypatch):
    from immich_memories import generate_route_map as gm

    day, course, passes = _three_passes()
    # WHY: use invented passes on the synthetic track in place of the bundled geography.
    monkeypatch.setattr(gm, "passed_on", lambda *_: passes)
    options = {"surface": {"word": "gravel", "share": 0.55, "stretches": []}}
    said = gm._said(day, course, options, "en")

    assert sorted(p.name.split(" · ")[0] for p in said.places) == sorted(p.name for p in passes)
    assert sum(place.part is not None for place in said.places) == 3


def test_verified_sectors_keep_their_own_slots_beside_the_climbs(monkeypatch):
    from immich_memories import generate_route_map as gm

    day, course, passes = _three_passes()
    sectors = [
        Passed(frozenset({"cobbles"}), f"Lane {i}", at, None) for i, at in enumerate([5800, 11900])
    ]
    found = names_on_route(day, course, "en", passes, [], [])._replace(sectors=sectors)
    # WHY: a confirmed sector requires road geometry, independent of how much the map tells.
    monkeypatch.setattr(gm, "names_on_route", lambda *_: found)
    said = gm._said(day, course, {}, "en")
    assert {p.name.split(" · ")[0] for p in said.places} == {p.name for p in [*passes, *sectors]}


def test_a_road_does_not_replace_the_verified_name_of_its_climb():
    from immich_memories.route_map.climbs import detected_climbs, fallback_climbs

    day, course, passes = _three_passes()
    detected = detected_climbs(course)
    road = detected[0]._replace(kind="road", name="Ridge road")
    climbs = fallback_climbs(course, passes, [road], detected=detected)
    assert [climb.name for climb in climbs] == ["West", "Middle", "East"]


def test_an_automatic_map_reserves_a_pause_for_every_verified_pass():
    from pathlib import Path

    from immich_memories.analysis.dynamic.context import FilmContext
    from immich_memories.analysis.dynamic.route_passages import RoutePassages
    from immich_memories.analysis.dynamic.step import DynamicStep
    from immich_memories.route_map.pace import MAP_SECONDS, READ_SECONDS
    from immich_memories.tracks.routes import Role
    from tests.test_route_passages import SHARES, film_of, outing, videos

    hike = outing(5, SHARES)
    cut = videos(film_of(others=0))
    film = FilmContext(
        Path(),
        "trip",
        (),
        automatic_length=True,
        route_stops=lambda _day, course, _grounds: [
            course.length * f for f in (0.2, 0.4, 0.7, 0.95)
        ],
    )
    maker = RoutePassages([hike], film, role=Role.CENTRE)
    plan = DynamicStep(7, (maker,)).plan(cut)
    [unit] = plan.units
    assert not unit.options["follows"]
    assert unit.beats * plan.beat_seconds >= MAP_SECONDS + 4 * READ_SECONDS - plan.beat_seconds
    assert not plan.lengths


def test_planning_finds_the_same_passes_in_route_order_without_a_server(monkeypatch):
    from immich_memories.config.loader import Config
    from immich_memories.route_map import names_on_route as naming

    day, course, passes = _three_passes()
    # WHY: use the same local pass marks for planning and the synthetic hike.
    monkeypatch.setattr(naming, "passed_on", lambda *_: passes)
    stops = naming.route_stops(day, course, [], config=Config())

    assert stops == pytest.approx([p.along for p in passes], abs=20.0)


@pytest.mark.parametrize(
    ("name", "offset", "told"), [("West", 44, True), ("Side", 44, False), ("West", 160, False)]
)
def test_a_known_rise_can_promote_a_verified_road_without_claiming_its_summit(name, offset, told):
    from immich_memories.route_map.climbs import detected_climbs, fallback_climbs
    from immich_memories.route_map.highlights import highlights_on

    day, course, marks = _three_passes()
    day = replace(day, sport=SportFamily.RIDE)
    hill = Passed(frozenset({"climb", "pass"}), name, 1600, 600, away=offset, links=9)
    detected = detected_climbs(course)
    road = detected[0]._replace(kind="road", name="Westgate")
    climbs = fallback_climbs(course, [hill, *marks[1:]], [road], detected=detected)
    selected = highlights_on(day, course, climbs)
    assert ("Westgate" in {part.name for part in selected}) is told
    assert {part.name for part in selected if part.kind == "pass"} == {"Middle", "East"}
