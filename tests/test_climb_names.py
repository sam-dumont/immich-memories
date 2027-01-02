"""Names from synthetic map squares. Only the recording can supply the climb."""

from __future__ import annotations

import numpy as np
import pytest

from immich_memories.route_map.climb_names import matched_climbs, reached_peak
from immich_memories.route_map.climbs import detected_climbs, fallback_climbs
from immich_memories.route_map.course import Course
from immich_memories.route_map.named_ways import Passed
from immich_memories.route_map.names_on_route import names_on_route
from immich_memories.route_map.plane import Plane
from immich_memories.tracks.line import Line
from immich_memories.tracks.rules import SportFamily
from tests.test_route_lookups import day_on


def _route(heights=(100, 200, 100), *, lat=0.0, lon=0.0):
    distance = np.linspace(0, len(heights) - 1, 501)
    line = Line(
        distance * 100,
        lat + distance / 100,
        np.full_like(distance, lon),
        np.interp(distance, np.arange(len(heights)), heights),
        np.full_like(distance, np.nan),
    )
    plane = Plane.around([line])
    return Course.of([line], plane), plane


def test_the_heights_find_each_climb_before_any_names_are_known():
    course, _ = _route((100, 101, 200, 190, 310, 120, 225))

    first, second = detected_climbs(course)

    assert first.since == pytest.approx(course.length / 6, abs=10)
    assert first.until == pytest.approx(course.length * 4 / 6, abs=10)
    assert first.rise == pytest.approx(209, abs=4)
    assert second.since == pytest.approx(course.length * 5 / 6, abs=10)
    assert second.until == course.length
    assert second.top == pytest.approx(225, abs=2)


def _point(name, *, lat=0.01, lon=0.0, **tags):
    return {"type": "node", "lat": lat, "lon": lon, "tags": {"name": name, **tags}}


def _matched(*elements, locale="en", **recording):

    course, plane = _route(**recording)
    return matched_climbs(course, plane, detected_climbs(course), list(elements), locale)


@pytest.mark.parametrize("tag", [{"mountain_pass": "yes"}, {"natural": "saddle"}])
def test_a_pass_at_the_top_takes_its_name_in_the_film_language_or_the_local_one(tag):
    top = _point("風", lat=36.01, lon=135, **tag, **{"name:es": "Viento"})

    [local] = _matched(top, lat=36, lon=135)
    [translated] = _matched(top, locale="es-MX", lat=36, lon=135)

    assert (local.kind, local.name, translated.name) == ("pass", "風", "Viento")
    assert translated.top == pytest.approx(200, abs=1)


def test_a_reached_summit_takes_second_place_to_a_pass_on_it():
    peak = _point("Pico", natural="peak", ele="201", lat=-22.99, lon=-65)
    saddle = _point("Abra", natural="saddle", lat=-22.99, lon=-65)

    [summit] = _matched(peak, lat=-23, lon=-65)
    [crossing] = _matched(peak, saddle, lat=-23, lon=-65)

    assert (summit.kind, summit.name) == ("mountain", "Pico")
    assert crossing.name == "Abra"


@pytest.mark.parametrize(
    "point",
    [
        _point("Unsurveyed", natural="peak"),
        _point("Higher", natural="peak", ele="285"),
        _point("Unknown", natural="peak", ele="unknown"),
        _point("Invalid", natural="peak", ele="nan"),
        _point("Across", natural="peak", ele="200", lon=0.002),
        _point("Below", natural="saddle", ele="110"),
        _point("En route", lat=0.004, **{"mountain_pass": "yes"}),
    ],
)
def test_a_mapped_point_needs_to_be_reached_at_the_top(point):
    assert _matched(point) == []


def test_a_downhill_recording_can_start_at_a_peak_without_having_a_climb():

    course, plane = _route((200, 150, 100))
    summit = _point("Stone", natural="peak", lat=0.0, ele="202")
    saddle = _point("Wind", natural="saddle", lat=0.0)
    higher = _point("Ice", natural="peak", lat=0.0, ele="350")

    assert not detected_climbs(course)
    assert reached_peak(course, plane, [saddle, higher], "en") is None
    peak = reached_peak(course, plane, [summit, saddle, higher], "en")
    assert peak and (peak.name, peak.along, peak.height) == ("Stone", 0.0, 202)


def _way(name, start=0.0, end=0.01, lon=0.0, highway="secondary", **tags):
    return {
        "type": "way",
        "tags": {"name": name, "highway": highway, **tags},
        "geometry": [{"lat": lat, "lon": lon} for lat in (start, end)],
    }


def test_one_road_carries_most_of_the_climb_even_when_split_into_several_ways():
    road = [
        _way("Ridge Road", 0.003, 0.0),
        _way("Ridge Road", 0.003, 0.006),
        _way("Upper Lane", 0.006, 0.01),
    ]
    [climb] = _matched(*road)
    assert (climb.name, climb.kind) == ("Ridge Road", "road")
    [summit] = _matched(*road, _point("Ridge", natural="peak", ele="200"))
    assert summit.name == "Ridge"


def test_a_street_beside_an_unnamed_road_and_a_path_do_not_name_the_climb():
    beside = _way("Parallel", lon=0.00005)
    assert _matched(beside, _way("")) == []
    assert _matched(beside, _way("Shortcut", highway="path")) == []
    assert _matched(_way("Trail", highway="footway"), _point("Stop", highway="bus_stop")) == []
    assert _matched(_way("Lower", end=0.004), _way("Upper", start=0.006)) == []


def test_a_pass_or_peak_on_a_different_trail_at_the_same_height_is_not_reached():
    summit = _point("Reached", natural="peak", ele="200")
    beside = _point("Nearby", natural="saddle", lon=0.001)
    assert not _matched(_point("Distant", natural="peak", ele="220", lon=0.001))
    [match] = _matched(beside, summit)
    assert match.name == "Reached"


def test_two_conflicting_pass_names_leave_the_top_unnamed():
    first = _point("First", natural="saddle")
    second = _point("Second", **{"mountain_pass": "yes"})
    assert _matched(first, second) == []
    assert _matched(second, first) == []
    assert [each.name for each in _matched(first, first)] == ["First"]


def test_bundled_fallback_skips_resorts_and_checks_mountain_height_and_position():

    course, _ = _route()
    [ascent] = detected_climbs(course)
    mountain = Passed(frozenset({"mountain"}), "Rock", ascent.until, 203, links=17)
    resort = Passed(frozenset({"resort"}), "Park", ascent.until, 200)
    for wrong in (
        resort,
        mountain._replace(height=None),
        mountain._replace(height=255),
        mountain._replace(away=100),
    ):
        assert not fallback_climbs(course, [wrong])

    [known] = fallback_climbs(course, [mountain, resort])
    assert (known.name, known.kind, known.links) == ("Rock", "mountain", 17)
    mapped = _matched(_point("Gap", natural="saddle"))
    assert fallback_climbs(course, [mountain], mapped) == mapped


def test_a_mapped_peak_needs_the_right_elevation_at_the_actual_passage():
    lower = _point("Unreached", natural="peak", lat=0.009, ele="600")
    assert _matched(lower, heights=(100, 600, 100)) == []


def test_a_gap_between_two_level_recordings_never_counts_as_a_climb():

    lines = [
        Line(np.arange(20.0) + start, np.arange(20.0) / 10000, np.zeros(20), np.full(20, high))
        for start, high in ((0, 100.0), (500, 300.0))
    ]
    course = Course.of(lines, Plane.around(lines))
    summit = Passed(frozenset({"mountain"}), "Cliff", course.along[course.starts[1]], 300)
    assert not detected_climbs(course)
    assert not fallback_climbs(course, [summit])


def test_a_street_needs_a_clear_majority_including_the_halfway_case():
    assert not _matched(_way("West", lon=-0.00003), _way("East", lon=0.00003))
    assert not _matched(_way("Bottom", end=0.005))
    assert not _matched(_way("Top", start=0.005))


def test_the_same_translation_on_different_roads_does_not_make_one_long_road():
    lower = _way("Rouge", end=0.003, **{"name:en": "Red Road"})
    upper = _way("Roja", start=0.003, end=0.006, **{"name:en": "Red Road"})
    assert _matched(lower, upper) == []
    [translated] = _matched(_way("Rouge", **{"name:en": "Red Road"}))
    assert translated.name == "Red Road"


def test_a_point_alone_cannot_turn_a_rising_road_into_a_climb():

    course, _ = _route((100, 145, 152, 159))
    point = Passed(frozenset({"climb"}), "Rise", 400, None)
    assert not detected_climbs(course)
    assert not fallback_climbs(course, [point])


def test_a_bundled_hill_off_the_way_cannot_name_an_ascent():
    course, _ = _route()
    [ascent] = detected_climbs(course)
    hill = Passed(frozenset({"climb"}), "Hill", ascent.until, 200, away=290)
    assert fallback_climbs(course, [hill]) == []
    [on_way] = fallback_climbs(course, [hill._replace(away=0)])
    assert on_way.name == "Hill"


@pytest.mark.parametrize(
    ("sport", "kinds", "expected"),
    [
        pytest.param(SportFamily.FOOT, {"climb"}, [], id="walk"),
        pytest.param(SportFamily.RUN, {"climb"}, [], id="run"),
        pytest.param(SportFamily.RIDE, {"climb"}, ["Cinderwheel"], id="ride"),
        pytest.param(SportFamily.FOOT, {"climb", "pass"}, ["Cinderwheel"], id="walk-over-pass"),
    ],
)
def test_a_bundled_road_climb_names_only_a_ride_unless_it_is_also_a_pass(sport, kinds, expected):
    day, course = day_on(sport)
    top = Passed(frozenset(kinds), "Cinderwheel", course.length, 405, away=12)

    names = names_on_route(day, course, "en", [top], [], [])

    assert [climb.name for climb in names.climbs] == expected


def test_a_bundled_pass_marks_the_top_of_the_ascent():
    course, _ = _route()
    [ascent] = detected_climbs(course)
    crossing = Passed(frozenset({"pass"}), "Saddle", ascent.until, 200)
    [match] = fallback_climbs(course, [crossing])
    assert match.kind == "pass"
    assert match.until == ascent.until


@pytest.mark.parametrize(("middle", "expected"), [(7000, []), (2000, ["highest point 2,000 m"])])
def test_a_ski_day_needs_steady_heights_to_show_its_highest_point(middle, expected):
    from immich_memories.route_map.ski import ski_stops

    course, plane = _route((2000, 2000, 2000))
    course.altitudes[len(course.along) // 2] = middle

    assert [stop.name for stop in ski_stops(course, plane, [], [], "en")] == expected


def test_a_ski_peak_always_needs_its_own_height_even_when_tagged_as_a_pass():
    course, plane = _route()
    mixed = _point("Unverified", natural="peak", **{"mountain_pass": "yes"})
    assert reached_peak(course, plane, [mixed], "en") is None


def test_a_ten_metre_position_error_needs_an_isolated_top():
    summit = _point("Stone", natural="peak", ele="200", lon=10 / 111200)
    rival = _point("Rock", natural="peak", ele="200", lon=-11 / 111200)
    assert [climb.name for climb in _matched(summit)] == ["Stone"]
    assert not _matched(summit, rival)

    course, plane = _route()
    peak = reached_peak(course, plane, [summit], "en")
    assert peak and peak.name == "Stone"
    assert reached_peak(course, plane, [summit, rival], "en") is None
    [rise] = detected_climbs(course)
    point = Passed(frozenset({"mountain"}), "Stone", rise.until, 200, away=10)
    assert [climb.name for climb in fallback_climbs(course, [point])] == ["Stone"]
    assert not fallback_climbs(course, [point, point._replace(name="Rock", away=11)])


@pytest.mark.parametrize("drift", [35, -35])
def test_two_other_mapped_heights_can_confirm_a_constant_altimeter_error(drift):
    from immich_memories.route_map.ski import ski_stops

    course, plane = _route(tuple(h + drift for h in (100, 200, 100)))
    climbs = detected_climbs(course)
    [rise] = climbs
    summit = _point("Stone", natural="peak", ele="200")
    west = _point("West", lat=0.005, natural="saddle", ele="150")
    east = _point("East", lat=0.015, natural="saddle", ele="150")
    assert not matched_climbs(course, plane, climbs, [summit], "en")
    assert not matched_climbs(course, plane, climbs, [summit, west, west], "en")
    nodes = [summit, west, east]
    [hit] = matched_climbs(course, plane, climbs, nodes, "en")
    assert (hit.name, hit.top, hit.rise) == ("Stone", 200, rise.rise)
    peak = reached_peak(course, plane, nodes, "en")
    assert peak and peak.name == "Stone"

    summit = Passed(frozenset({"mountain"}), "Stone", rise.until, 200)
    anchors = [
        Passed(frozenset({"pass"}), name, course.length * share, 150)
        for name, share in (("West", 0.25), ("East", 0.75))
    ]
    assert not fallback_climbs(course, [summit])
    assert not fallback_climbs(course, [summit, anchors[0], anchors[1]._replace(height=100)])
    [hit] = fallback_climbs(course, [summit, *anchors])
    assert (hit.name, hit.top, hit.rise) == ("Stone", 200, rise.rise)
    [ski] = ski_stops(course, plane, [summit, *anchors], [], "en")
    assert ski.name.startswith("Stone")


def test_a_calibrated_pass_shows_the_mapped_height_without_changing_the_ascent():
    course, plane = _route((135, 235, 135))
    [rise] = detected_climbs(course)
    nodes = [
        _point("Gap", natural="saddle", ele="200"),
        _point("West", lat=0.005, natural="saddle", ele="150"),
        _point("East", lat=0.015, natural="saddle", ele="150"),
    ]
    [mapped] = matched_climbs(course, plane, [rise], nodes, "en")
    assert (mapped.kind, mapped.top, mapped.rise) == ("pass", 200, rise.rise)
    passed = [
        Passed(
            frozenset({"pass"}),
            node["tags"]["name"],
            course.length * node["lat"] / 0.02,
            float(node["tags"]["ele"]),
        )
        for node in nodes
    ]
    [bundled] = fallback_climbs(course, passed)
    assert (bundled.kind, bundled.top, bundled.rise) == ("pass", 200, rise.rise)


def test_only_an_isolated_mountain_can_be_up_to_fifty_metres_off_the_way():
    course, _ = _route((100, 350, 100))
    [rise] = detected_climbs(course)
    # The nearest position is still on the slope, below the recorded crest.
    point = Passed(frozenset({"mountain"}), "Stone", rise.until - 110, 365, away=50)
    [hit] = fallback_climbs(course, [point])
    assert (hit.name, hit.until, hit.top) == ("Stone", rise.until, 365)
    for wrong in (
        point._replace(away=50.1),
        point._replace(rough=True),
        point._replace(height=395),
        point._replace(kinds=frozenset({"pass"})),
        point._replace(along=rise.until - 150),
    ):
        assert not fallback_climbs(course, [wrong])
    assert not fallback_climbs(course, [point, point._replace(name="Rival", away=30)])
