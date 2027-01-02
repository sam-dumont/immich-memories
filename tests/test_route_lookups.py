"""Only ask for names that the recording could support."""

from dataclasses import replace
from functools import partial

import httpx
import numpy as np
import pytest

from immich_memories import generate_route_map
from immich_memories.config.loader import Config
from immich_memories.route_map.climbs import Climb
from immich_memories.route_map.course import Course, Plane
from immich_memories.route_map.facts import asking_nobody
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


@pytest.fixture
def overpass(tmp_path, monkeypatch):
    day, course = day_on(SportFamily.FOOT)
    peak = _peak(day.pieces[0].line)
    hosts, waits = [], []
    replies = []

    def respond(request):
        hosts.append(request.url.host)
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    # WHY: send the real query to a fake transport.
    transport = httpx.MockTransport(respond)
    monkeypatch.setattr(httpx, "Client", partial(httpx.Client, transport=transport))
    # WHY: check the server's requested delay without waiting.
    monkeypatch.setattr("immich_memories.route_map.roads.time.sleep", waits.append)

    def lookup(*answers, second=False, private=False):
        network = {"map_tiles": True, "overpass_url": "https://first.invalid"}
        if second:
            network["overpass_fallback_url"] = "https://second.invalid"
        cfg = Config(network=network)
        cfg.cache.directory = str(tmp_path)
        if private:
            cfg = asking_nobody(cfg)
            assert not cfg.network.overpass_url and not cfg.network.overpass_fallback_url
        replies.extend(answers)
        return [item["tags"]["name"] for item in features_on(day, course, [], [], cfg)]

    return lookup, httpx.Response(200, json={"elements": [peak]}), hosts, waits


def test_busy_map_server_gets_one_retry_after_the_requested_wait(overpass):
    lookup, answer, hosts, waits = overpass
    assert lookup(httpx.Response(429, headers={"Retry-After": "2"}), answer) == ["Cumbre"]
    assert hosts == ["first.invalid", "first.invalid"]
    assert waits == [2]


def test_a_second_map_server_answers_under_the_first_servers_cache_key(overpass):
    lookup, answer, hosts, waits = overpass
    assert lookup(httpx.Response(504), httpx.Response(504), answer, second=True) == ["Cumbre"]
    assert lookup() == ["Cumbre"]
    assert hosts == ["first.invalid", "first.invalid", "second.invalid"]
    assert waits == [3]


def test_a_bad_map_request_is_not_retried(overpass):
    lookup, _, hosts, waits = overpass
    assert lookup(httpx.Response(400)) == []
    assert hosts == ["first.invalid"]
    assert not waits


def test_two_failed_map_servers_are_left_alone_for_the_next_film(overpass):
    lookup, _, hosts, waits = overpass
    assert lookup(httpx.Response(503), httpx.Response(503), httpx.Response(503), second=True) == []
    assert hosts == ["first.invalid", "first.invalid", "second.invalid"]
    assert lookup(second=True) == []
    assert len(hosts) == 3 and waits == [3]


@pytest.mark.parametrize(
    ("failure", "wait"),
    [(httpx.Response(502, headers={"Retry-After": "90"}), 10), (httpx.ReadTimeout("late"), 3)],
)
def test_without_a_second_server_two_attempts_are_the_limit(overpass, failure, wait):
    lookup, _, hosts, waits = overpass
    assert lookup(failure, httpx.Response(504)) == []
    assert hosts == ["first.invalid", "first.invalid"]
    assert waits == [wait]


def test_asking_nobody_leaves_both_map_servers_alone(overpass):
    lookup, _, hosts, waits = overpass
    assert lookup(second=True, private=True) == []
    assert not hosts and not waits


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


def test_a_film_groups_only_missing_squares_and_saves_each_days_answer(tmp_path, monkeypatch):
    import json

    from immich_memories.route_map import roads
    from immich_memories.route_map.lookup import cache_features

    address = "https://test.invalid"
    peak = 'node["natural"="peak"]["name"]'
    street = 'way["highway"]'
    first = {(20, 10): {peak}}
    second = {(20, 10): {street}, (21, 10): {peak}}
    third = {(22, 10): {peak}}
    cached = {(23, 10): {peak}}
    top = {"type": "node", "lat": 2.01, "lon": 1.01, "tags": {"natural": "peak", "name": "Oak"}}
    road = {"type": "way", "geometry": [{"lat": 2.05, "lon": 1.08}], "tags": {"highway": "path"}}
    asked = []

    def answer(_, query, client):
        asked.append(query)
        return json.dumps({"elements": [] if len(asked) == 1 else [top, road]}).encode()

    # WHY: capture the complete Overpass request without contacting a server.
    monkeypatch.setattr(roads, "_asked", answer)
    assert mapped_features(address, tmp_path, cached) == []
    days = [second, first, third, first, cached]
    cache_features(address, tmp_path, days)
    assert mapped_features(address, tmp_path, first) == [top]
    assert mapped_features(address, tmp_path, second) == [road]
    assert mapped_features(address, tmp_path, third) == []
    cache_features(address, tmp_path, days[::-1])
    assert len(asked) == 2
    assert asked[1] == (
        f"[out:json][timeout:25];({peak}(2.0,1.0,2.1,1.1);{street}(2.0,1.0,2.1,1.1);"
        f"{peak}(2.1,1.0,2.2,1.1);{peak}(2.2,1.0,2.3,1.1););out tags geom;"
    )


def test_ground_preparation_batches_only_maps_actually_drawn(tmp_path, monkeypatch):
    from datetime import timedelta

    from immich_memories.analysis.dynamic.units import Unit
    from immich_memories.generate import GenerationParams
    from immich_memories.generate_dynamic import Studio, UnitToDraw
    from immich_memories.generate_film_effects import FilmEffects
    from immich_memories.processing.assembly_config import (
        AssemblySettings,
        standalone_assembly_encoding_plan,
    )
    from immich_memories.route_map import roads
    from immich_memories.route_map.names import ROUTE_ABOVE
    from immich_memories.tracks.routes import FilmRoutes

    day, _ = day_on(SportFamily.FOOT)
    piece = day.pieces[0]
    days = [
        replace(
            day,
            day=day.day + timedelta(days=i),
            pieces=(
                replace(piece, line=replace(piece.line, longitudes=piece.line.longitudes + i)),
            ),
        )
        for i in range(3)
    ]
    maps = [
        UnitToDraw(
            Unit("passage", (), effect=ROUTE_ABOVE, options={"day": d.day.isoformat(), "seed": 1}),
            20,
            (),
            None,
        )
        for d in days[:2]
    ]
    cfg = Config()
    cfg.cache.directory = str(tmp_path)
    cfg.network.overpass_url = "https://test.invalid"
    cfg.network.map_tiles = True
    params = GenerationParams(
        clips=[],
        output_path=tmp_path / "film.mp4",
        config=cfg,
        privacy_mode=True,
        photo_fps=24,
        film_effects=FilmEffects(routes=FilmRoutes(days=tuple(days))),
    )
    settings = AssemblySettings(encoding_plan=standalone_assembly_encoding_plan(28))
    studio = Studio(params, settings, tmp_path, {})
    queries = []

    def answer(_, query, client):
        queries.append(query)
        return b'{"elements":[]}'

    # WHY: capture requests and avoid real map tiles or video setup.
    monkeypatch.setattr(roads, "_asked", answer)
    monkeypatch.setattr(generate_route_map, "ground_for_all", lambda *_: True)
    monkeypatch.setattr(generate_route_map, "detect_photo_resolution", lambda _: (1920, 1080))
    generate_route_map.with_ground_for_all(maps, studio)
    assert not queries
    params.privacy_mode = False
    generate_route_map.with_ground_for_all(maps, studio)
    generate_route_map.with_ground_for_all(maps[::-1], studio)
    [query] = queries
    assert "110.5" in query and "111.5" in query and "112.5" not in query


def test_a_refused_film_stops_then_retries_on_a_later_render(tmp_path, monkeypatch):
    import os
    import time

    from immich_memories.route_map import roads
    from immich_memories.route_map.lookup import cache_features

    address = "https://test.invalid"
    peak = 'node["natural"="peak"]["name"]'
    days = [{(a, 1): {peak} for a in range(start, start + 40)} for start in (0, 40, 80)]
    queries = []

    def answer(_, query, client):
        queries.append(query)
        if len(queries) <= 2:
            httpx.Response(429, request=httpx.Request("POST", address)).raise_for_status()
        return b'{"elements":[]}'

    # WHY: a refusal and a later successful response from the same map service.
    monkeypatch.setattr(roads, "_asked", answer)
    monkeypatch.setattr(roads.time, "sleep", lambda _: None)
    cache_features(address, tmp_path, days)
    cache_features(address, tmp_path, days)
    assert len(queries) == 2 and queries[0] == queries[1]
    assert not list(tmp_path.glob("*.roads"))

    [failure] = tmp_path.glob("*.failed")
    earlier = time.time() - 3601
    os.utime(failure, (earlier, earlier))
    cache_features(address, tmp_path, days)
    assert [query.count(peak) for query in queries] == [80, 80, 80, 40]
    assert all(not mapped_features(address, tmp_path, day) for day in days)
    assert len(queries) == 4


def test_a_combined_answer_keeps_the_ski_area_and_sector_with_their_own_map(tmp_path, monkeypatch):
    import json

    from immich_memories.route_map import roads
    from immich_memories.route_map.grounds import Mark
    from immich_memories.route_map.lookup import cache_features

    line, course = slope()
    address = "https://test.invalid"
    ski = questions(line, course, SportFamily.SKI, [], [])
    ride = questions(line, course, SportFamily.RIDE, [], [Mark(0, course.length)])
    point = {"lat": float(line.latitudes[0]), "lon": float(line.longitudes[0])}
    area = {
        "type": "relation",
        "members": [{"type": "way", "geometry": [point]}],
        "tags": {"name": "High Meadows", "landuse": "winter_sports"},
    }
    stones = {"type": "way", "geometry": [point], "tags": {"highway": "track", "surface": "sett"}}
    # WHY: the same public square has two different kinds of mapped features.
    body = json.dumps({"elements": [area, stones]}).encode()
    monkeypatch.setattr(roads, "_asked", lambda *_: body)
    cache_features(address, tmp_path, [ski, ride])
    assert mapped_features(address, tmp_path, ski) == [area]
    assert mapped_features(address, tmp_path, ride) == [stones]


@pytest.fixture
def limited_map(monkeypatch):
    from immich_memories.route_map import roads

    top = {"type": "node", "lat": 2.15, "lon": 1.05, "tags": {"natural": "peak", "name": "Fir"}}
    requests = []

    def respond(request):
        requests.append(request)
        if len(requests) == 1 or request.url.host == "second.invalid":
            return httpx.Response(200, content=b'{"elements":[]}' + b" " * 256)
        return httpx.Response(200, json={"elements": [top]})

    # WHY: use the real streaming reader with a small limit and no map server.
    monkeypatch.setattr(roads, "_LARGEST_ANSWER", 256)
    monkeypatch.setattr(
        httpx, "Client", partial(httpx.Client, transport=httpx.MockTransport(respond))
    )
    return requests, top


def test_a_reply_over_the_limit_does_not_cost_another_map_its_names(tmp_path, limited_map):
    requests, top = limited_map
    address = "https://first.invalid"
    peak = 'node["natural"="peak"]["name"]'
    large = {(20, 10): {peak}}
    small = {(21, 10): {peak}}
    assert not mapped_features(address, tmp_path, large)
    assert not list(tmp_path.glob("*.roads"))
    assert not mapped_features(address, tmp_path, large)
    assert mapped_features(address, tmp_path, small) == [top]
    assert len(requests) == 2


def test_an_oversized_group_leaves_the_next_batch_intact(tmp_path, limited_map):
    import os
    import time

    from immich_memories.route_map.lookup import cache_features
    from immich_memories.route_map.roads import MapServer

    requests, top = limited_map
    address = MapServer("https://first.invalid", "https://second.invalid")
    peak = 'node["natural"="peak"]["name"]'
    days = [{(a, 10): {peak} for a in range(start, start + 40)} for start in (-60, -20)]
    last = {(21, 10): {peak}}

    cache_features(address, tmp_path, [*days, last])
    assert [r.url.host for r in requests] == ["first.invalid", "second.invalid", "first.invalid"]
    for day in days:
        assert not mapped_features(address, tmp_path, day)
    assert mapped_features(address, tmp_path, last) == [top]
    cache_features(address, tmp_path, [*days, last])
    assert len(requests) == 3

    # An expired hold allows a fresh group, with no request for the day already cached.
    earlier = time.time() - 3601
    for marker in tmp_path.glob("*.failed"):
        os.utime(marker, (earlier, earlier))
    cache_features(address, tmp_path, [*days, last])
    assert len(requests) == 4 and requests[-1].content == requests[0].content
    assert mapped_features(address, tmp_path, last) == [top]


def test_an_oversized_answer_allows_a_cached_reply_from_the_second_server(overpass, monkeypatch):
    from immich_memories.route_map import roads

    lookup, answer, hosts, waits = overpass
    # WHY: check a byte over the local limit and a reply exactly at it.
    monkeypatch.setattr(roads, "_LARGEST_ANSWER", len(answer.content))
    large = httpx.Response(200, content=answer.content + b" ")
    assert lookup(large, answer, second=True) == ["Cumbre"]
    assert lookup() == ["Cumbre"]
    assert hosts == ["first.invalid", "second.invalid"] and not waits
