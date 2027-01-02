"""What the marker tells of a highlighted climb as it goes."""

from dataclasses import replace

import numpy as np
import pytest

from immich_memories.route_map.course import Course
from immich_memories.route_map.highlights import Highlight
from immich_memories.route_map.journey import Wait
from immich_memories.route_map.pace import WAIT_SECONDS
from immich_memories.route_map.painter import Place, Said
from immich_memories.route_map.plane import Plane
from immich_memories.route_map.series import Measured
from immich_memories.titles.map_pins import clear_of, draw_spots
from tests.route_map.scenes import drawn, winding
from tests.route_map.test_painter import COURSE, TOTAL, on_way, painter

CLIMB = Highlight(Measured.HEIGHT, 0.2 * TOTAL, 0.8 * TOTAL, 1.0, 0.065, "Pass")
MIDDLE = TOTAL / 2


@pytest.fixture
def seen(monkeypatch):
    seen = []

    def read(frame, spots, ink):
        seen.extend(spot for spot, share in spots if spot and share > 0)
        return draw_spots(frame, spots, ink)

    # WHY: read what goes to the map's lettering step without OCR.
    monkeypatch.setattr("immich_memories.route_map.painter.draw_spots", read)
    return seen


def test_the_grade_follows_the_marker_only_on_the_highlighted_climb(seen):
    summit = on_way("Pass · 7%", CLIMB.until)._replace(part=CLIMB)
    heights = 100 + 0.04 * COURSE.along + 0.05 * np.maximum(COURSE.along - TOTAL / 2, 0)
    route = replace(COURSE, altitudes=heights)
    one = painter(said=Said(places=[summit]), starts=0, ends=1, on=route, tilted=False)
    assert one.told == {summit.name}

    def shown(share):
        number = int(np.searchsorted(one.ride.along, share * TOTAL))
        seen.clear()
        one.frame(number)
        return [spot.name for spot in seen]

    assert shown(0.1) == []
    assert shown(0.35) == ["+4%"]
    assert shown(0.65) == ["+9%"]
    assert shown(0.9) == [summit.name]


def test_one_bad_height_does_not_change_the_grade():
    heights = 100 + 0.07 * COURSE.along
    heights[np.argmin(abs(COURSE.along - MIDDLE - 100))] += 25
    route = replace(COURSE, altitudes=heights)

    assert CLIMB.grade(route, MIDDLE) == pytest.approx(0.07)


def test_heights_that_swing_more_than_the_rise_give_no_grade():
    heights = 100 + 0.07 * COURSE.along
    heights[::2] += 20
    route = replace(COURSE, altitudes=heights)

    assert CLIMB.grade(route, MIDDLE) is None


def test_a_hole_filled_in_to_draw_the_profile_gives_no_grade():
    line = winding()
    along = line.along()
    heights = 100 + 0.07 * along
    heights[abs(along - MIDDLE) < 200] = np.nan
    line = replace(line, altitudes=heights)
    route = Course.of([line], Plane.around([line]))

    assert CLIMB.grade(route, MIDDLE) is None
    assert CLIMB.grade(route, MIDDLE + 500) == pytest.approx(0.07)


def test_a_pause_to_read_the_climb_shows_both_its_mean_and_the_grade_here(seen):
    place = on_way("Climb · 7%", MIDDLE)._replace(part=CLIMB)
    route = replace(COURSE, altitudes=100 + 0.09 * COURSE.along)
    wait = Wait(MIDDLE, 2, tells=place.name)
    one = painter(
        said=Said(places=[place]), on=route, starts=0, ends=1, waits=(wait,), tilted=False
    )

    [(_, start)] = one.ride.waits
    one.frame(round((start + 1) * one.ride.fps))

    assert [spot.name for spot in seen] == [place.name, "+9%"]
    assert seen[0].font.size >= int(0.07 * min(one.size))
    assert seen[1].font.size >= int(0.08 * min(one.size))
    assert clear_of(seen[0].letters, seen[1].letters, one.size) == 1


def test_a_picture_opening_from_the_marker_does_not_cover_half_a_grade(seen):
    summit = on_way("Pass", CLIMB.until)._replace(part=CLIMB)
    route = replace(COURSE, altitudes=100 + 0.06 * COURSE.along)
    wait = Wait(MIDDLE, WAIT_SECONDS, picture=np.full((120, 120, 3), 128, np.uint8))
    one = painter(
        said=Said(places=[summit]), on=route, starts=0, ends=1, waits=(wait,), tilted=False
    )
    [(_, start)] = one.ride.waits

    one.frame(round((start + 0.3) * one.ride.fps))

    assert not one.without_room
    assert not seen


@pytest.mark.parametrize("slope", [0.0, -0.07, 0.6])
def test_the_flat_the_way_down_and_an_impossible_pitch_have_no_grade(slope):
    route = replace(COURSE, altitudes=100 + slope * COURSE.along)

    assert CLIMB.grade(route, MIDDLE) is None


def test_the_grade_stops_at_breaks_in_the_recording():
    heights = np.where(COURSE.along < MIDDLE, 100, 500)
    route = replace(COURSE, altitudes=heights, starts=(0, len(heights) // 2))

    assert CLIMB.grade(route, MIDDLE + 5) is None
    assert CLIMB.grade(replace(route, altitudes=None), MIDDLE) is None


def test_an_effort_on_a_hill_keeps_its_own_label_without_a_grade():
    route = replace(COURSE, altitudes=100 + 0.09 * COURSE.along)
    effort = replace(CLIMB, what=Measured.POWER, mean=200)
    descent = replace(CLIMB, mean=-0.05)

    assert effort.grade(route, MIDDLE) is None
    assert descent.grade(route, MIDDLE) is None


def test_the_grade_finds_room_past_a_switchback_and_the_climb_name(seen):
    # The road doubles back three times just below the marker.
    at = np.linspace(0, 7, 7001)
    route = drawn(
        np.interp(at, range(8), [-6000, 6000, 6000, -6000, -6000, 6000, 6000, -6000]),
        np.interp(at, range(8), np.repeat(np.arange(4), 2) * 160),
    )
    middle = route.length - 6000
    route = replace(route, altitudes=100 + 0.07 * np.maximum(0, route.along - middle + 1000))
    climb = Highlight(Measured.HEIGHT, middle - 1000, middle + 1000, 1, 0.07, "Rise")
    x, y = route.at(middle)
    place = Place("Rise · 2 km · 7%", middle, float(x), float(y), part=climb)
    wait = Wait(middle, 2, tells=place.name)
    one = painter(
        said=Said(places=[place]), on=route, starts=0, ends=1, waits=(wait,), tilted=False
    )
    [(_, start)] = one.ride.waits
    number = round((start + 1) * one.ride.fps)
    one.frame(number)

    assert [spot.name for spot in seen] == [place.name, "+7%"]
    label, grade = seen[0].letters, seen[1].letters
    assert clear_of(label, grade, one.size) == 1
    way, _ = one._placed(one._lens(number), np.linspace(0, one.ride.along[number], 4000))
    x, y = way.T
    assert not (
        (grade.left <= x) & (x <= grade.right) & (grade.top <= y) & (y <= grade.bottom)
    ).any()


def test_a_long_caption_keeps_the_name_above_the_numbers_in_portrait(seen):
    along = np.linspace(0, 10000, 501)
    route = drawn(np.zeros_like(along), along)
    route = replace(route, altitudes=100 + 0.07 * route.along)
    part = replace(CLIMB, since=1000, until=route.length)
    x, y = route.at(route.length)
    short = Place("High Ridge of the Lanterns", route.length, float(x), float(y), part=part)
    full = short._replace(
        name="High Ridge of the Lanterns · 9 km · 7% · 1 hr 15 mins", others=(short,), quiet=True
    )
    wait = Wait(route.length - 1, 2, tells=full.name)
    one = painter(
        (360, 640),
        said=Said(places=[full]),
        on=route,
        starts=0,
        ends=1,
        waits=(wait,),
        tilted=False,
    )
    [(_, start)] = one.ride.waits
    one.frame(round((start + 1) * one.ride.fps))
    assert seen[0].name == full.name
    assert seen[0].font.size >= int(0.048 * min(one.size))
    assert seen[0].letters.bottom - seen[0].letters.top > 0.075 * min(one.size)


def test_a_long_pass_name_wraps_beside_the_road_without_losing_a_word(seen):
    route = drawn([0, 3000], [0, 10000])
    part = replace(CLIMB, since=3000, until=5000, name="Golden Lantern")
    x, y = route.at(part.until)
    pass_name = Place(part.name, part.until, float(x), float(y), part)
    one = painter((360, 640), Said(places=[pass_name]), on=route, starts=0, ends=1, tilted=False)
    one.frame(int(np.searchsorted(one.ride.along, part.until)) + one.ride.fps)
    assert [spot.rows for spot in seen] == [("Golden", "Lantern")]
