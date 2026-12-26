"""Which pictures stand on a route, and the look each day gets."""

from __future__ import annotations

from datetime import date

import numpy as np

from immich_memories.route_map.chooser import (
    best_part,
    extras_to_add,
    looks_for,
    looks_of,
    rows_on_the_route,
)
from immich_memories.route_map.colours import PALETTE, nearest_to, of_a_journey
from immich_memories.route_map.scene import Look
from immich_memories.tracks.events import EventShot
from immich_memories.tracks.pictures import Confidence, PlacedBy, RoutePicture, When
from immich_memories.tracks.routes import RouteDay, RoutePiece, TrackPart
from immich_memories.tracks.rules import SportFamily
from tests.route_map.scenes import winding


def on_route(name: str, share: float, *, shows=None, person=False) -> RoutePicture:
    moment = share * 1000
    return RoutePicture(
        name, moment, When.ON_THE_WAY, share, moment, Confidence.SURE,
        PlacedBy.TIME_AND_PLACE, shows, person,
    )  # fmt: skip


PLACED = {
    name: on_route(name, share) for name, share in zip("abcd", (0.1, 0.3, 0.5, 0.9), strict=True)
}


def names(row) -> list[str]:
    return [picture.asset_id for screen in row for picture in screen]


def test_a_shot_that_has_to_stay_ends_a_row():
    screens = [("a",), ("video",), ("b",), ("c", "d")]
    rows = rows_on_the_route(screens, PLACED, set("abcd"))
    assert [names(row) for row in rows] == [["a"], ["b", "c", "d"]]


def test_the_route_is_never_taken_backwards():
    rows = rows_on_the_route([("c",), ("a",), ("b",), ("d", "c")], PLACED, set("abcd"))
    assert [names(row) for row in rows] == [["c"], ["a", "b"]]


def test_a_shared_screen_moves_whole_or_not_at_all():
    rows = rows_on_the_route([("a",), ("b", "c"), ("d",)], PLACED, set("abcd"))
    assert names(best_part(rows, 2)) in (["b", "c"],)
    assert not rows_on_the_route([("a", "b")], PLACED, {"a"})


def test_what_only_an_event_has_comes_before_more_pictures():
    medal = {**PLACED, "m": on_route("m", 1.0, shows=EventShot.MEDAL, person=True)}
    rows = rows_on_the_route([("a",), ("b",), ("video",), ("m",)], medal, set("abm"))
    assert names(best_part(rows, 5)) == ["m"]


def test_an_extra_picture_brings_another_place():
    close, far = on_route("close", 0.31, person=True), on_route("far", 0.7)
    assert extras_to_add([PLACED["b"]], [close, far], 3) == [far]
    assert extras_to_add([], [close, far], 1) == [close]


def test_an_event_is_told_from_start_to_finish_and_the_rest_is_spread_over_the_course():
    start = on_route("start", 0.0, shows=EventShot.START)
    number = on_route("number", 0.08, shows=EventShot.START_NUMBER)
    finish = on_route("finish", 1.0, shows=EventShot.FINISH)
    medal = on_route("medal", 1.0, shows=EventShot.MEDAL)
    course = [on_route(f"way-{n}", n / 20, shows=EventShot.COURSE) for n in range(3, 18)]

    added = extras_to_add([], [*course, medal, finish, number, start], 5)

    # The start, the finish and the road between them come before a second picture of either.
    assert [*added[:2], added[3]] == [start, finish, number]
    assert [round(picture.share, 2) for picture in (added[2], added[4])] == [0.5, 0.75]


def test_the_finish_the_film_shows_is_told_once():
    start = on_route("start", 0.0, shows=EventShot.START)
    number = on_route("number", 0.08, shows=EventShot.START_NUMBER)
    finish = on_route("finish", 1.0, shows=EventShot.FINISH)
    way = on_route("way", 0.4, shows=EventShot.COURSE)
    assert extras_to_add([finish], [way, number, start], 2) == [start, way]


def test_the_films_person_comes_before_what_a_picture_shows():
    start = on_route("start", 0.0, shows=EventShot.START)
    person = on_route("person", 0.5, person=True)
    assert extras_to_add([], [start, person], 1) == [person]


def day_of(line) -> RouteDay:
    when = date(2024, 5, 4)
    piece = RoutePiece(when, line, TrackPart("t", 0.0, line.start, line.end))
    return RouteDay(when, (piece,), SportFamily.RIDE, line.metres, line.climb)


def test_only_a_real_climb_gets_a_profile_and_only_altitudes_a_drawn_map():
    flat = winding()
    flat = type(flat)(flat.times, flat.latitudes, flat.longitudes, flat.altitudes * 0 + 12)
    assert set(looks_for(day_of(winding()))) == set(Look)
    assert Look.PROFILE not in looks_for(day_of(flat))
    assert set(looks_for(day_of(winding(heights=False)))) == {Look.MAP, Look.FOLLOW}


def test_looks_change_from_map_to_map_and_with_the_film():
    days = [day_of(winding())] * 6
    films = [looks_of(days, seed) for seed in range(12)]
    assert all(a != b for film in films for a, b in zip(film, film[1:], strict=False))
    assert films[3] == looks_of(days, 3)
    assert len({tuple(film) for film in films}) > 6


def test_a_single_route_takes_the_colour_of_its_pictures():
    blue = np.full((64, 64, 3), (20, 120, 240), np.uint8)
    grey = np.full((64, 64, 3), 128, np.uint8)
    assert nearest_to([blue], 0) == (38, 168, 255)
    assert nearest_to([grey], 2) == PALETTE[2]
    assert len({of_a_journey(4, day) for day in range(6)}) == 6
