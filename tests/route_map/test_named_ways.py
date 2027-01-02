"""Names out of the file that ships with the app: only where they belong."""

from __future__ import annotations

import socket

import numpy as np
import pytest

from immich_memories.route_map.climbs import named_climbs
from immich_memories.route_map.course import Course
from immich_memories.route_map.laps import circuits_on
from immich_memories.route_map.named_ways import Passed, _rows, hardest_of, passed_on, sectors_on
from immich_memories.route_map.plane import Plane
from immich_memories.tracks.line import Line


def way(
    middle: tuple[float, float],
    at=(0, 0.5, 1),
    metres=(300, 900, 300),
    *,
    kilometres=20.0,
    aside=0.0,
    powers=None,
):
    """A way due north over a place, `metres` high at the shares `at` of it."""
    share = np.linspace(0, 1, 800)
    latitude, longitude = middle
    line = Line(
        1_700_000_000 + share * 4 * 3600,
        latitude + (share - 0.5) * kilometres / 111.2,
        np.full(800, longitude + aside / 111_200 / np.cos(np.radians(latitude))),
        np.interp(share, at, metres),
        np.full(800, np.nan) if powers is None else np.interp(share, *powers),
    )
    return Course.of([line], Plane.around([line])), [line]


# Points as the file has them, on three continents.
MUUR = (50.7725, 3.8900)
ARBRE = (50.5897, 3.2300)


def _row(name: str) -> tuple[float, float, float | None]:
    """Where the file has a name for the first time, and how high."""
    rows = (row.split("\t") for row in _rows())
    wanted = name.lower()
    found = next(row for row in rows if wanted in [each.split("=")[-1].lower() for each in row[4:]])
    return float(found[1]), float(found[2]), float(found[3]) if found[3] else None


def names(course, lines, locale="en"):
    return [climb.name for climb in named_climbs(course, passed_on(course, lines, locale))]


def test_a_pass_that_was_climbed_has_its_name_and_the_climb_is_found_in_the_heights():
    latitude, longitude, high = _row("Col de Vence")
    course, lines = way(
        (latitude, longitude), (0, 0.2, 0.5, 1), (high - 500, high - 500, high, high - 400)
    )

    [climb] = named_climbs(course, passed_on(course, lines, "fr"))

    assert climb.name == "Col de Vence"
    assert climb.since == pytest.approx(4_000, abs=150)
    assert climb.until == pytest.approx(10_000, abs=150)
    assert climb.rise == pytest.approx(500, abs=10)


@pytest.mark.parametrize(
    ("aside", "at", "above"),
    [
        (400, (0, 0.5, 1), (-500, 0, -400)),
        (0, (0, 0.5, 1), (-500, 300, -400)),
        (0, (0, 0.5, 1), (0, 0, 0)),
        (0, (0, 0.5, 1), (-500, 0, 500)),
        (0, (0, 0.5, 1), (500, 0, 500)),
    ],
    ids=["beside it", "at another height", "flat", "on the way higher up", "down to it"],
)
def test_a_pass_that_was_not_climbed_to_has_none(aside, at, above):
    latitude, longitude, high = _row("Col de Vence")

    assert not names(*way((latitude, longitude), at, [high + each for each in above], aside=aside))


def test_the_nearest_of_two_names_wins_and_two_as_near_are_none():
    course, _ = way((0, 0), (0, 0.5, 1), (0, 600, 0))
    one = Passed(frozenset({"pass"}), "One", 10_000, None, 10)
    beside = Passed(frozenset({"pass"}), "Other", 10_050, None, 30)
    further = beside._replace(away=110)

    assert [climb.name for climb in named_climbs(course, [one])] == ["One"]
    assert named_climbs(course, [one, beside]) == []
    assert [climb.name for climb in named_climbs(course, [further, one])] == ["One"]


def test_a_climb_that_ends_on_a_mountain_has_its_name():
    """On three continents, and up a road that ends a little below the top."""
    for name in ("Mont Ventoux", "Pikes Peak", "Haleakalā"):
        latitude, longitude, high = _row(name)
        up = (0, 0.1, 0.5, 1), (high - 900, high - 900, high - 20, high - 700)
        assert names(*way((latitude, longitude), *up, aside=200)) == [name]
        assert names(*way((latitude, longitude), (0, 1), (high - 900, high - 890))) == []


def test_a_point_known_to_the_minute_is_found_by_its_height():
    """The point of the Ventoux is almost a kilometre from its top. That of Pikes Peak isn't."""
    for name, further_off in (("Mont Ventoux", ["Mont Ventoux"]), ("Pikes Peak", [])):
        latitude, longitude, high = _row(name)
        for top, found in ((high, further_off), (high - 45, [])):
            up = (0, 0.1, 0.5, 1), (high - 900, high - 900, top, high - 700)
            assert names(*way((latitude, longitude), *up, aside=900)) == found


def test_a_pass_below_the_top_does_not_name_the_climb_to_it():
    course, _ = way((0, 0), (0, 0.5, 1), (0, 1000, 0))
    below = Passed(frozenset({"pass"}), "Below", 10_390, None)

    assert named_climbs(course, [below]) == []
    assert named_climbs(course, [below._replace(along=10_100)])


def test_a_climb_starts_after_the_last_descent():
    course, _ = way((0, 0), (0, 0.3, 0.5, 0.8, 1), (0, 900, 400, 1000, 500))
    tops = [
        Passed(frozenset({"pass"}), "First", 6_000, None),
        Passed(frozenset({"pass"}), "Second", 16_000, None),
    ]

    first, second = named_climbs(course, tops)
    assert (first.name, second.name) == ("First", "Second")
    assert second.rise == pytest.approx(600, abs=10)


def test_a_pass_comes_before_a_mountain_beside_it_and_the_nearer_of_two_mountains_wins():
    course, _ = way((0, 0), (0, 0.5, 1), (0, 600, 0))
    peak, further, over = (
        Passed(frozenset({"mountain"}), "Peak", 10_000, 620, 90),
        Passed(frozenset({"mountain"}), "Further", 10_020, 610, 250),
        Passed(frozenset({"pass"}), "Pass", 10_000, 600, 20),
    )

    assert [climb.name for climb in named_climbs(course, [further, peak])] == ["Peak"]
    assert [climb.name for climb in named_climbs(course, [peak, further, over])] == ["Pass"]


def test_a_short_steep_road_is_a_climb_and_a_flat_one_is_not():
    hill = (0, 0.48, 0.52, 0.54, 1), (20, 20, 95, 60, 40)

    assert names(*way(MUUR, *hill)) == ["Muur van Geraardsbergen"]
    assert names(*way(MUUR, *hill), "fr") == ["Mur de Grammont"]
    assert names(*way(MUUR, (0, 1), (20, 25))) == []


def test_a_hill_with_cobbles_is_both_and_a_flat_top_is_a_top():
    course, lines = way(MUUR, (0, 0.48, 0.52, 0.54, 1), (20, 20, 95, 60, 40))
    [muur] = passed_on(course, lines, "nl")
    assert muur.kinds == {"climb", "cobbles"}

    latitude, longitude, high = _row("Berendries")
    heights = [high - 70, high - 70, high, high, high - 60]
    assert names(*way((latitude, longitude), (0, 0.42, 0.5, 0.56, 1), heights)) == ["Berendries"]


def test_a_place_is_called_what_it_is_called_there_or_in_english():
    """In a language Wikidata has no name in: never in that of a third country."""
    for there, called in {
        "Col du Galibier": "Col du Galibier",
        "Passo dello Stelvio": "Passo dello Stelvio",
        "Muur van Geraardsbergen": "Muur van Geraardsbergen",
    }.items():
        assert _row(there)
        latitude, longitude, _ = _row(there)
        passed = passed_on(*way((latitude, longitude)), "xx")
        assert min(passed, key=lambda each: each.away).name == called


def test_the_bundled_list_has_no_duplicate_rows():
    rows = _rows()
    assert len(rows) == len(set(rows))


def test_a_resort_alias_is_not_part_of_the_french_name():
    names = [
        label[3:]
        for row in _rows()
        if "resort" in row.split("\t", 1)[0]
        for label in row.split("\t")[5:]
        if label.startswith("fr=")
    ]
    assert names
    assert not any(name.casefold().startswith("station de ski ") for name in names)


def test_a_sector_name_copied_into_another_language_loses_the_local_prefix_too():
    names = [
        label[3:]
        for row in _rows()
        if "cobbles" in row.split("\t", 1)[0]
        for label in row.split("\t")[5:]
        if label.startswith("en=")
    ]
    assert names
    assert not any(name.casefold().startswith("secteur pavé ") for name in names)


def test_a_cobbled_sector_loses_the_name_of_its_class_and_keeps_that_of_the_place():
    latitude, longitude, _ = _row("Quiévy à Saint-Python")

    [sector] = passed_on(*way((latitude, longitude)), "fr")

    assert (sector.kinds, sector.name) == ({"cobbles"}, "Quiévy à Saint-Python")


def test_public_names_carry_their_coverage_and_length_offline(monkeypatch):
    from immich_memories.route_map import named_ways

    rows = ["cobbles\t0.0000\t0.0000\t\tRoad\tfr=Chemin\tlinks=11\tmetres=2300"]
    monkeypatch.setattr(named_ways, "_rows", lambda: rows)

    [sector] = passed_on(*way((0, 0)), "fr")

    assert (sector.name, sector.links, sector.metres) == ("Chemin", 11, 2300)


def test_sectors_with_wider_coverage_or_more_cobbles_come_before_personal_effort():
    course, _ = way((0, 0), powers=((0, 0.5, 1), (100, 300, 100)))
    known = Passed(frozenset({"cobbles"}), "One", 1000, None, links=12)
    long = Passed(known.kinds, "Two", 18000, None, links=2, metres=2400)
    fast = Passed(known.kinds, "Three", 10000, None, links=2, metres=900)

    assert hardest_of([fast, long, known], course, 1) == [known]
    assert hardest_of([fast, long, known], course, 2) == [known, long]


def test_of_many_sectors_those_where_somebody_worked_the_hardest_are_told():
    course, _ = way((0, 0), powers=((0, 0.5, 1), (100, 300, 100)))
    sectors = [
        Passed(frozenset({"cobbles"}), name, at, None)
        for name, at in (("a", 1e3), ("b", 9e3), ("c", 11e3))
    ]

    assert [each.name for each in hardest_of(sectors, course, 2)] == ["b", "c"]
    assert hardest_of(sectors, course, 0) == []


@pytest.mark.parametrize("locale", ["ja", "ru", "pt-BR"])
def test_a_language_without_a_name_of_its_own_has_the_one_used_there(locale):
    latitude, longitude, _ = _row("Quiévy à Saint-Python")

    [sector] = passed_on(*way((latitude, longitude)), locale)

    assert sector.name


def test_nobody_is_asked(monkeypatch):
    def refused(*_args, **_kwargs):
        raise AssertionError("asked somebody")

    monkeypatch.setattr(socket.socket, "connect", refused)

    assert passed_on(*way(ARBRE), "en")


def at(name: str, kinds: str, along: float, height: float | None = None, away: float = 0.0):
    return Passed(frozenset({kinds}), name, along, height, away)


def test_a_road_over_a_pass_can_climb_on_a_little():
    top = [at("Top", "pass", 10_000)]
    for more, called in ((60, ["Top"]), (250, [])):
        course, _ = way((0, 0), (0, 0.5, 0.55, 1), (0, 1000, 1000 + more, 0))
        assert [climb.name for climb in named_climbs(course, top)] == called


def test_a_cobbled_sector_is_no_climb():
    course, _ = way((0, 0))
    assert named_climbs(course, [at("Sector", "cobbles", 9_900)]) == []


def test_a_pass_has_the_name_before_the_resort_on_it():
    course, _ = way((0, 0))
    both = [at("Resort", "resort", 10_000), at("Pass", "pass", 10_000, away=90)]
    assert [climb.name for climb in named_climbs(course, both)] == ["Pass"]
    assert [climb.name for climb in named_climbs(course, both[:1])] == ["Resort"]


def test_a_hill_climbed_twice_is_found_twice():
    latitude, longitude, _ = _row("Muur van Geraardsbergen")
    share = np.linspace(0, 1, 2400)
    # Over it, back over it, and over it again.
    beyond = np.interp(share, (0, 1 / 3, 2 / 3, 1), (-0.05, 0.05, -0.05, 0.05))
    line = Line(
        1_700_000_000 + share * 14_400,
        latitude + beyond,
        np.full(2400, longitude),
        np.maximum(20, 110 - 0.08 * np.abs(beyond) * 111_200),
        np.full(2400, np.nan),
    )
    course = Course.of([line], Plane.around([line]))

    passed = passed_on(course, [line], "nl")
    climbs = named_climbs(course, passed)
    assert [climb.name for climb in climbs] == ["Muur van Geraardsbergen"] * 3
    assert len(hardest_of(sectors_on(passed), course, 5)) == 1


def test_two_sectors_at_one_spot_have_no_name():
    here, there = at("Here", "cobbles", 5_000), at("There", "cobbles", 5_004)
    assert sectors_on([here, there]) == []
    assert sectors_on([here, at("Next", "cobbles", 5_800)])[0] is here


@pytest.mark.parametrize(
    "times, lap, called", [(3, 6_283, ["Ring"]), (1, 6_283, []), (3, 5_000, [])]
)
def test_a_circuit_is_known_by_its_lap(times, lap, called):
    turned = np.linspace(0, times * 2 * np.pi, 800 * times)
    line = Line(
        1_700_000_000 + turned * 100,
        1_000 * np.sin(turned) / 111_200,
        1_000 * np.cos(turned) / 111_200,
        np.full(turned.shape, 50.0),
        np.full(turned.shape, np.nan),
    )
    course = Course.of([line], Plane.around([line]))
    ring = at("Ring", "circuit", course.length / times / 2, lap)
    assert [each.name for each in circuits_on(course, [ring])] == called


def test_what_comes_long_after_a_top_is_another_climb():
    course, _ = way((0, 0), (0, 0.4, 0.5, 0.65, 0.95, 1), (20, 20, 110, 105, 190, 20))
    assert [each.name for each in named_climbs(course, [at("Hill", "pass", 10_000)])] == ["Hill"]
