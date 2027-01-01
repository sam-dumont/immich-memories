"""Only ask for names that the recording could support."""

from dataclasses import replace

import numpy as np

from immich_memories import generate_route_map
from immich_memories.config.loader import Config
from immich_memories.route_map.climbs import Climb
from immich_memories.route_map.course import Course, Plane
from immich_memories.route_map.highlights import highlights_on
from immich_memories.route_map.lookup import mapped_features, questions
from immich_memories.route_map.named_ways import Passed, passed_on
from immich_memories.route_map.names_on_route import features_on, names_on_route
from immich_memories.route_map.roads import CREDIT, boxes, local_name, squares_of
from immich_memories.route_map.stretches import surfaces_under
from immich_memories.route_map.totals import parts_of
from immich_memories.tracks.line import Line
from immich_memories.tracks.measuring import Source
from immich_memories.tracks.rules import SportFamily
from tests.route_map.test_painter import TOTAL, Said, on_way, painter
from tests.test_route_passages import SHARES, outing


def test_prefer_film_language_then_local_spelling():
    tags = {"name:es": "Sierra Clara", "name": "Serra Clara"}
    assert local_name(tags, "es-MX") == "Sierra Clara"
    assert local_name(tags, "sv") == "Serra Clara"
    assert local_name({"name:es": "Pinar"}, "de") == ""


def slope():
    samples = np.linspace(0, 1, 200)
    line = Line(samples * 600, -30.1423 + samples * 0.054, samples * 0 + 110.524, samples * 405)
    return line, Course.of([line], Plane.around([line]))


def test_questions_only_for_detected_features_in_their_own_squares():
    line, course = slope()
    assert not questions(line, course, SportFamily.RIDE, [], [])
    climb = Climb("", 0, course.length / 2, 200)
    q = questions(line, course, SportFamily.RIDE, [climb], [])
    assert list(q) == squares_of(line)[:1]
    assert len(boxes(list(q))) == 1
    tags = " ".join(next(iter(q.values())))
    assert "mountain_pass" in tags and "saddle" in tags and "peak" in tags
    assert "highway" in tags and "surface" not in tags and "winter_sports" not in tags
    from immich_memories.route_map.grounds import Mark

    stones = questions(line, course, SportFamily.RIDE, [], [Mark(0, course.length)])
    assert len(questions(line, course, SportFamily.RIDE, [], [Mark(0, course.length / 2)])) == 1
    assert set(stones) == set(squares_of(line))
    assert all("surface" in part for group in stones.values() for part in group)
    snow = questions(line, course, SportFamily.SKI, [], [])
    assert all("highway" not in part for group in snow.values() for part in group)
    assert any("winter_sports" in part for group in snow.values() for part in group)


def test_equally_close_streets_cannot_give_a_name():
    x, y = np.arange(20.0), np.zeros(20)
    roads = [("East", x, y + 2), ("West", x, y - 2)]
    assert not any(surfaces_under(x, y, roads, unambiguous=True))
    assert not any(surfaces_under(x, y, roads[::-1], unambiguous=True))
    assert all(surfaces_under(x, y, roads + [("Middle", x, y)], unambiguous=True) == "Middle")


def day_on(sport):
    line, course = slope()
    day = outing(5, SHARES)
    return replace(
        day, pieces=(replace(day.pieces[0], line=line),), length_by=Source.DEVICE, sport=sport
    ), course


def test_named_lift_is_never_an_ascent():
    day, course = day_on(SportFamily.SKI)
    lift = Climb("Pine", 0, course.length, 405, 405)
    assert not any(part.name for part in highlights_on(day, course, [lift]))


def test_road_and_peak_tell_different_facts():
    day, course = day_on(SportFamily.FOOT)
    up = Climb("Serra", 0, course.length, 405, 405, kind="mountain")
    peak = parts_of(day, course, "en", 1, [up])[0][1]
    way = parts_of(day, course, "en", 1, [up._replace(kind="road")])[0][1]
    assert "405" in peak and "Serra" in peak
    assert "Road" in way and "Serra" in way and "405" not in way


def _peak(line):
    return {
        "type": "node",
        "tags": {"natural": "peak", "name": "Cumbre", "ele": "405"},
        "lat": line.latitudes[-1],
        "lon": line.longitudes[-1],
    }


def test_the_resort_and_the_high_point_are_distinct_from_the_lift():
    day, course = day_on(SportFamily.SKI)
    line = day.pieces[0].line
    town = Passed(frozenset({"resort"}), "High Meadows", 0, None)
    a = names_on_route(day, course, "en", [town], [], [_peak(line)])
    assert [s.name for s in a.stops] == ["High Meadows", "Cumbre (405 m)"]
    assert a.stops[-1].along == course.length and not a.climbs
    silent = names_on_route(day, course, "en", [], [], [])
    assert len(silent.stops) == 1 and "highest" in silent.stops[0].name


def test_a_hike_shows_the_reached_top_with_credit_even_without_surface_marks(monkeypatch):
    day, course = day_on(SportFamily.FOOT)
    # WHY: provide a map reply without connecting to a server.
    monkeypatch.setattr(generate_route_map, "features_on", lambda *_: [_peak(day.pieces[0].line)])
    said = generate_route_map._said(day, course, {}, "en")
    assert said.credit == CREDIT
    assert "Cumbre" in said.places[0].name and "405" in said.places[0].name
    assert said.places[0].comes == course.length


def test_a_rounded_position_and_its_height_must_agree_at_one_sample(monkeypatch):
    from immich_memories.route_map import named_ways

    # WHY: make the rounded gazetteer point coincide with the start, not the top.
    monkeypatch.setattr(named_ways, "_rows", lambda: ["mountain\t0\t0\t100\tOak"])
    row = np.linspace(0, 1, 100)
    line = Line(row * 600, row * 0.009, row * 0, row * 100)
    course = Course.of([line], Plane.around([line]))
    assert all(point.away > 900 for point in passed_on(course, [line], "en"))


def test_resort_polygon_outweighs_a_nearby_bundled_point():
    day, course = day_on(SportFamily.SKI)
    town = Passed(frozenset({"resort"}), "High Meadows", 0, None, away=990)
    boundary = {
        "type": "way",
        "tags": {"landuse": "winter_sports", "name": "High Meadows"},
        "geometry": [
            {"lat": a, "lon": b}
            for a, b in [(-30.16, 110.3), (-30.17, 110.31), (-30.18, 110.3), (-30.16, 110.3)]
        ],
    }
    assert not any(
        x.name == town.name for x in names_on_route(day, course, "en", [town], [], [boundary]).stops
    )


def test_a_sector_on_a_later_piece_cannot_appear_at_the_end_of_this_one():
    place = on_way("Last bend", TOTAL * 0.8)
    one = painter(said=Said(places=(place,), goes_on=True), starts=0.0, ends=0.5)
    assert one._come(place.comes, len(one) - 1) == 0


def test_invalid_map_coordinates_do_not_name_or_break_a_film(tmp_path, monkeypatch):
    from immich_memories.route_map import roads

    # WHY: a malformed external response should exercise the cache and parsing code offline.
    monkeypatch.setattr(
        roads,
        "_asked",
        lambda *_: (
            b'{"elements":[{"type":"node","tags":{"natural":"peak","name":"Oak","ele":"405"}}]}'
        ),
    )
    assert (
        mapped_features("https://test.invalid", tmp_path, {(32, 45): {'node["natural"="peak"]'}})
        == []
    )


def test_two_films_ask_only_once_and_only_when_permitted(tmp_path, monkeypatch):
    import json

    from immich_memories.route_map import roads

    day, course = day_on(SportFamily.FOOT)
    answers = [_peak(day.pieces[0].line)]
    calls = []

    def answer(_, query, client):
        calls.append(query)
        return json.dumps({"elements": answers}).encode()

    # WHY: exercise the request and disk cache with no real map service or home.
    monkeypatch.setattr(roads, "_asked", answer)
    cfg = Config()
    monkeypatch.setattr(
        "immich_memories.route_map.names_on_route.ground_folder", lambda _: tmp_path
    )
    assert not features_on(day, course, [], [], cfg)
    cfg.network.overpass_url = "https://test.invalid"
    cfg.network.map_tiles = False
    assert not features_on(day, course, [], [], cfg)
    cfg.network.map_tiles = True
    assert not calls
    assert features_on(day, course, [], [], cfg) == answers
    assert features_on(day, course, [], [], cfg) == answers
    assert len(calls) == 1 and "110.524" not in calls[0]
    assert not features_on(replace(day, sport=SportFamily.OTHER), course, [], [], cfg)
    assert not mapped_features(
        cfg.network.overpass_url, tmp_path, {(a, 0): {"way"} for a in range(81)}
    )


def test_a_sector_name_can_move_only_within_the_measured_stones():
    from immich_memories.route_map.names_on_route import Names

    day, course = day_on(SportFamily.RIDE)
    sector = Passed(frozenset({"cobbles"}), "Old Port", 1000, None, metres=3600, span=(750, 1250))
    [first] = generate_route_map._named_parts(day, course, "en", 1, [], Names([], [], [sector]))
    assert first.comes == 1000
    positions = {(p.x, p.y) for p in first.others}
    assert {tuple(map(float, course.at(m))) for m in (750.0, 1250.0)} <= positions
    assert positions <= {tuple(map(float, course.at(m))) for m in np.linspace(750, 1250, 5)}
    assert all(p.comes == first.comes and p.name == first.name for p in first.others)
    assert any(p.quiet for p in first.others) and not first.quiet


def test_when_the_sensor_drifts_the_name_carries_the_mapped_summit_height():
    peak = Passed(frozenset({"mountain"}), "Cumbre", 0, 399)
    for sport in (SportFamily.FOOT, SportFamily.SKI):
        day, course = day_on(sport)
        node = _peak(day.pieces[0].line)
        node["tags"]["ele"] = "399"
        for elements in ([node], []):
            named = names_on_route(
                day, course, "en", [peak._replace(along=course.length)], [], elements
            )
            [place] = generate_route_map._named_parts(day, course, "en", 1, [], named)
            assert "Cumbre (399" in place.name


def test_named_climb_can_use_the_compact_label_without_retiming():
    day, course = day_on(SportFamily.FOOT)
    from immich_memories.route_map.names_on_route import Names

    climb = Climb("Green Ridge", 0, course.length, 405, 405, kind="mountain")
    [first] = generate_route_map._named_parts(day, course, "en", 1, [], Names([], [climb], []))
    assert any(p.quiet and "405" in p.name for p in first.others)
    assert all(p.comes == first.comes for p in first.others)
