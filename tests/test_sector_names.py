"""A named sector needs a stretch on the recorded way, in either direction."""

from __future__ import annotations

import numpy as np
import pytest

from immich_memories.route_map.course import Course
from immich_memories.route_map.grounds import Mark
from immich_memories.route_map.named_ways import Passed
from immich_memories.route_map.plane import Plane
from immich_memories.route_map.sector_names import named_sectors
from immich_memories.route_map.totals import Ground
from immich_memories.tracks.line import Line
from tests.tracks.synthetic import LON, north

_LINE = Line(np.arange(201.0), north(np.arange(201.0) * 10), np.full(201, LON), np.zeros(201))
_PLANE = Plane.around([_LINE])
_COURSE = Course.of([_LINE], _PLANE)
_STONES = Ground("cobbles", 0.5, [Mark(500, 1500)])


def way(start=500, end=1500, **tags):
    return {
        "type": "way",
        "tags": {"highway": "unclassified", "surface": "sett", **tags},
        "geometry": [{"lat": north(d), "lon": LON} for d in (start, end)],
    }


def sectors(*ways, passed=(), grounds=(_STONES,), locale="en"):
    return named_sectors(_COURSE, _PLANE, grounds, list(passed), list(ways), locale)


def test_a_sector_can_run_against_the_drawing_of_the_street():
    road = way(1500, 500, name="Road", **{"name:cobbles": "Knuckles"})
    [sector] = sectors(road)
    assert sector.name == "Knuckles"
    assert sector.kinds == {"cobbles"}
    assert sector.along == pytest.approx(1000, abs=10)
    assert sector.metres == pytest.approx(1000, abs=10)


def test_a_sector_name_uses_the_films_language_even_when_the_road_has_a_translation():
    road = way(**{"name:ja": "道", "name:cobbles": "Knuckles", "name:cobbles:ja": "拳;別名"})
    assert [s.name for s in sectors(road, locale="ja-JP")] == ["拳"]
    assert [s.name for s in sectors(road, locale="pl")] == ["Knuckles"]


def test_the_shipped_point_needs_the_same_uncontested_cobbles_when_a_lookup_falls_silent():
    known = Passed(frozenset({"cobbles"}), "Stones", 1000, None, links=15, metres=1300)
    assert sectors(passed=[known]) == [known]
    assert sectors(way(name="Just a street"), passed=[known]) == [known]
    assert sectors(passed=[known], grounds=()) == []
    gravel = Ground("gravel", 0.1, [Mark(750, 1200)])
    assert sectors(passed=[known], grounds=(_STONES, gravel)) == []
    assert sectors(passed=[known, known._replace(name="Other")]) == []
    assert sectors(passed=[known._replace(along=1800)]) == []


@pytest.mark.parametrize("key", ["alt_name", "loc_name"])
def test_a_shared_alias_across_two_streets_still_needs_independent_proof(key):
    first = way(500, 1000, name="Lower", **{key: "海の道;One"})
    last = way(1000, 1500, name="Upper", **{key: "海の道;Two"})
    assert sectors(first, last) == []
    known = Passed(frozenset({"cobbles"}), "海の道", 800, None)
    [sector] = sectors(first, last, passed=[known])
    assert (sector.name, sector.metres) == ("海の道", 1000)
    explicit = way(1000, 1500, name="Upper", **{"name:cobbles": "海の道"})
    [sector] = sectors(first, explicit)
    assert (sector.name, sector.metres) == ("海の道", 1000)
    assert sectors(first) == []
    assert sectors(first, way(1000, 1500, **first["tags"])) == []


def test_the_sector_point_confirms_a_local_alias_and_retains_its_rank():
    known = Passed(frozenset({"cobbles"}), "Needle", 800, None, links=17, metres=1200)
    road = way(name="Market", loc_name="Needle", **{"loc_name:es": "Aguja"})
    [sector] = sectors(road, passed=[known], locale="es")
    assert sector.name == "Aguja"
    assert (sector.links, sector.metres) == (17, 1200)
    assert sectors(way(name="Market", alt_name="Broad"), passed=[known]) == []


def test_a_sector_crossed_or_ridden_beside_cannot_supply_a_name_even_from_the_list():
    known = Passed(frozenset({"cobbles"}), "Stones", 1000, None)
    sector = way(**{"name:cobbles": known.name})
    assert sectors(sector, grounds=()) == []
    crossing = [{"lat": north(1000), "lon": LON + delta} for delta in (-0.01, 0.01)]
    assert sectors({**sector, "geometry": crossing}, passed=[known]) == []
    for corner in sector["geometry"]:
        corner["lon"] += 0.00005
    assert sectors(sector, way(name="Road"), passed=[known]) == []


def test_disagreeing_ways_on_the_same_stones_have_no_name_in_either_order():
    one = way(**{"name:cobbles": "Knuckles"})
    two = way(**{"name:cobbles": "Ribs"})
    assert sectors(one, two) == []
    assert sectors(two, one) == []
    assert [s.name for s in sectors(one, one)] == ["Knuckles"]


def test_the_footway_beside_the_ride_has_no_say():
    path = way(highway="footway", **{"name:cobbles": "North"})
    for corner in path["geometry"]:
        corner["lon"] += 0.00007
    assert sectors(path) == []
    assert sectors(way(highway="track", **{"name:cobbles": "South"}))[0].name == "South"


def test_the_same_translation_of_two_different_aliases_cannot_confirm_a_sector():
    first = way(500, 1000, name="One", alt_name="A", **{"alt_name:en": "Common"})
    last = way(1000, 1500, name="Two", alt_name="B", **{"alt_name:en": "Common"})
    assert sectors(first, last) == []


def test_the_shorter_known_name_ranks_the_same_sector_across_two_streets():
    known = Passed(frozenset({"cobbles"}), "Hill’s End", 800, None, links=17)
    first = way(500, 1000, name="West", alt_name="区 Hill's End;One")
    last = way(1000, 1500, name="East", alt_name="区 Hill's End;Two")
    [sector] = sectors(first, last, passed=[known])
    assert (sector.name, sector.links) == (known.name, known.links)
    other = known._replace(name="Bend")
    assert sectors(first, last, passed=[other]) == []


def test_an_incomplete_way_cannot_bridge_missing_geometry():
    road = way(**{"name:cobbles": "North"})
    road["geometry"].insert(1, None)
    assert sectors(road) == []


def test_point_on_a_parallel_road_does_not_name_a_cobbled_street():
    other = Passed(frozenset({"cobbles"}), "Upper", 900, None, away=110)
    assert not sectors(way(name="Lower"), passed=[other])


def test_typography_does_not_split_a_verified_stretch_at_the_sector_point():
    known = Passed(frozenset({"cobbles"}), "Stone's End", 1420, None)
    [match] = sectors(
        way(500, 1350, alt_name="Stone's End"),
        way(1350, 1500, alt_name="Stone’s End"),
        passed=[known],
    )
    assert match.name == known.name and match.metres == 1000


def test_each_local_alias_can_supply_the_independent_match():
    known = Passed(frozenset({"cobbles"}), "El Pinar", 800, None)
    for road in (way(alt_name="Vieja;Camino El Pinar"), way(alt_name="Vieja", loc_name="El Pinar")):
        [match] = sectors(road, passed=[known])
        assert match.name == known.name
        assert sectors(road) == []
