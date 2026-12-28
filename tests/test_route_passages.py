"""Where the map of a film about one outing stands, and when there is none."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.cost import Machine
from immich_memories.analysis.dynamic.cut import CutShot, SettledCut
from immich_memories.analysis.dynamic.route_passages import RoutePassages, route_passages
from immich_memories.analysis.dynamic.step import DynamicStep
from immich_memories.analysis.dynamic.units import PASSAGE
from immich_memories.route_map.names import ROUTE_ABOVE, ROUTE_TILTED
from immich_memories.route_map.roads import Road
from immich_memories.route_map.stretches import Surfaces
from immich_memories.tracks.line import Line
from immich_memories.tracks.pictures import Confidence, PlacedBy, RoutePicture, When
from immich_memories.tracks.routes import RouteDay, RoutePiece, TrackPart
from immich_memories.tracks.rules import SportFamily
from tests.route_map.scenes import winding

START = datetime(2024, 5, 4, 8, tzinfo=UTC)
DAY = date(2024, 5, 4)


def outing(hours: float, shares, *, unsure=()) -> RouteDay:
    line = winding(60)
    seconds = (line.times - line.times[0]) / (line.times[-1] - line.times[0]) * hours * 3600
    line = Line(START.timestamp() + seconds, line.latitudes, line.longitudes, line.altitudes)
    pictures = [
        RoutePicture(
            name, at := START.timestamp() + share * hours * 3600, When.ON_THE_WAY, share, at,
            Confidence.LIKELY if name in unsure else Confidence.SURE, PlacedBy.TIME,
        )
        for name, share in shares.items()
    ]  # fmt: skip
    part = TrackPart("t", 0.0, line.start, line.end)
    return RouteDay(
        DAY, (RoutePiece(DAY, line, part),), SportFamily.RIDE, line.metres, 640,
        pictures=tuple(pictures),
    )  # fmt: skip


SHARES = {"a": 0.09, "b": 0.36, "c": 0.4, "d": 0.63, "e": 0.83, "f": 0.88, "g": 1.0}


def film_of(names=tuple(SHARES), *, slots=(), seed=7, days=0, allowed=90.0):
    shots = tuple(
        CutShot(
            name, 4.0, taken_at=datetime(2024, 5, 4, 9) + timedelta(days=days * n),
            slot=next((slot for slot in slots if name in slot), ()),
        )
        for n, name in enumerate(names)
    )  # fmt: skip
    return SettledCut(shots, 7.5, allowed_seconds=allowed, seed=seed)


def planned(day, cut=None, *, product="special_day", machine=Machine.GPU, roads=()):
    context = FilmContext(Path(), product, (), machine=lambda: machine)
    surfaces = Surfaces.under([piece.line for piece in day.pieces], day.sport, roads)
    maker = RoutePassages(day, context, surfaces)
    units = DynamicStep(7, (maker,)).plan(cut or film_of()).units
    return [unit for unit in units if unit.kind == PASSAGE]


def beside(day, cut=None, **more):
    """The two shots its map stands between, None without a map."""
    units = planned(day, cut, **more)
    assert len(units) < 2
    return units[0].beside if units else None


def test_a_film_has_one_map_just_before_its_last_photo_of_the_way():
    assert beside(outing(8.5, SHARES)) == ("f", "g")
    # How long the day was changes nothing.
    assert beside(outing(0.8, SHARES)) == ("f", "g")


def test_photos_at_the_finish_all_come_after_the_map():
    # 60 km: from e on everybody stands at the finish.
    shares = SHARES | {"d": 0.62, "e": 0.993, "f": 0.996}
    assert beside(outing(8.5, shares)) == ("d", "e")


def test_photos_close_together_towards_the_end_keep_the_map_late():
    late = SHARES | {"d": 0.9, "e": 0.92, "f": 0.94, "g": 0.96}
    assert beside(outing(8.5, late)) == ("f", "g")


def test_a_film_of_finish_photos_alone_has_its_map_after_the_first():
    there = {name: 0.991 + share / 200 for name, share in SHARES.items()}
    assert beside(outing(8.5, there)) == ("a", "b")


def test_a_film_never_starts_or_ends_on_a_map():
    cut = film_of()
    [unit] = planned(outing(8.5, SHARES), cut)
    names = [shot.asset_id for shot in cut.shots]

    assert not unit.pictures
    assert names.index(unit.beside[1]) == names.index(unit.beside[0]) + 1


@pytest.mark.parametrize("names", [("a",), ("g",)])
def test_a_film_with_one_photo_has_no_map(names):
    assert planned(outing(8.5, SHARES), film_of(names)) == []


@pytest.mark.parametrize(("given", "maps"), [(14.0, 1), (0.0, 0)])
def test_the_time_the_length_gave_it_is_there_for_it(given, maps):
    cut = replace(film_of(allowed=28 + given), map_seconds=given)
    assert len(planned(outing(8.5, SHARES), cut)) == maps


@pytest.mark.parametrize(
    ("shots", "free", "maps"), [(7, 13, 0), (7, 15, 0), (7, 28, 1), (4, 15, 0)]
)
def test_a_length_somebody_asked_for_leaves_it_only_what_the_cut_left_free(shots, free, maps):
    """Shots of four seconds; it takes a quarter of the film at most."""
    cut = film_of(tuple(SHARES)[-shots:], allowed=4 * shots + free)
    assert len(planned(outing(8.5, SHARES), cut)) == maps


def test_the_whole_way_is_ridden_slowly_and_then_stands_still():
    [unit] = planned(outing(8.5, SHARES))
    [need] = unit.needs

    assert need.comfortable * 0.6 == pytest.approx(1.5 + 7.5 + 3.5 + 1.5)
    assert need.least * 0.6 == pytest.approx(1.5 + 7.5 + 2.5 + 1.5)


def test_a_shot_whose_place_is_in_doubt_has_no_map_beside_it():
    assert beside(outing(8.5, SHARES, unsure=("g",))) == ("e", "f")
    assert beside(outing(8.5, SHARES, unsure=("a", "c", "e", "g"))) is None


def test_a_position_on_the_route_is_no_doubt():
    """An event's photographer has a clock of their own, and stands beside the course."""
    day = outing(8.5, SHARES, unsure=SHARES)
    assert planned(day) == []

    stood = [replace(picture, placed_by=PlacedBy.PLACE) for picture in day.pictures]
    there = replace(day, pictures=tuple(stood[:2]), others=tuple(stood[2:]))
    assert beside(there) == ("f", "g")


def test_a_shared_screen_shrinks_and_opens_as_a_whole():
    day = outing(8.5, SHARES)

    assert beside(day, film_of(slots=(("f", "g"),))) == ("e", "f")
    assert beside(day, film_of(slots=(("d", "e"), ("f", "g")))) == ("e", "f")


def test_shots_out_of_the_order_of_the_way_have_no_map_between_them():
    assert beside(outing(8.5, SHARES), film_of(("a", "b", "g", "f"))) == ("b", "g")


@pytest.mark.parametrize(("product", "days"), [("year_in_review", 0), ("trip", 0), ("album", 30)])
def test_only_a_film_about_one_event_has_one(product, days):
    assert planned(outing(8.5, SHARES), film_of(days=days), product=product) == []


def test_settings_without_maps_have_no_maker_of_them():
    assert route_passages(FilmContext(Path(), "special_day", (), maps=False)) is None


def test_the_plan_names_moments_and_never_a_place():
    day = outing(8.5, SHARES)
    [unit] = planned(day)
    text = json.dumps(dict(unit.options))
    line = day.pieces[0].line

    for value in (*line.latitudes[::50], *line.longitudes[::50]):
        assert f"{value:.2f}" not in text


def test_the_seed_decides_how_it_looks():
    day = outing(8.5, SHARES)

    assert planned(day) == planned(day)
    maker = RoutePassages(day, FilmContext(Path(), "special_day", ()))
    [one], [two] = (list(maker.units(film_of(seed=seed))) for seed in (1, 2))
    assert one.options["seed"] != two.options["seed"]
    assert one.options["leans"] != two.options["leans"]


@pytest.mark.parametrize(
    ("machine", "effect"), [(Machine.GPU, ROUTE_TILTED), (Machine.CPU, ROUTE_ABOVE)]
)
def test_a_machine_without_a_graphics_chip_looks_from_above(machine, effect):
    assert {unit.effect for unit in planned(outing(8.5, SHARES), machine=machine)} == {effect}


def test_a_day_with_no_picture_along_the_way_has_no_map():
    assert planned(replace(outing(8.5, SHARES), pictures=())) == []


def road(day, since, until, surface="sett"):
    """A road under the way, from one share of it to another."""
    line = day.pieces[0].line
    along = line.along() / line.metres
    under = (along >= since) & (along <= until)
    return Road(surface, line.latitudes[under], line.longitudes[under])


# Between b and c, between c and d, and twice between d and e.
def stones(day):
    parts = (0.365, 0.395), (0.45, 0.6), (0.64, 0.7), (0.75, 0.82)
    return [road(day, *part) for part in parts]


def test_the_gap_with_the_most_to_tell_has_a_map_that_tells_it():
    day = outing(8.5, SHARES)
    whole, between = sorted(
        planned(day, film_of(allowed=100), roads=stones(day)),
        key=lambda unit: not unit.options["whole"],
    )

    assert whole.beside == ("f", "g")
    assert len(whole.options["surface"]["stretches"]) == 4
    assert between.beside == ("c", "d")
    assert between.options["surface"]["word"] == "cobbles"
    assert between.options["surface"]["share"] == pytest.approx(0.15, abs=0.01)
    [need] = between.needs
    assert need.comfortable * 0.6 == need.least * 0.6 == pytest.approx(8.5)


def test_the_same_thing_is_not_told_by_two_maps_and_another_one_is():
    day = outing(8.5, SHARES)
    only_stones = planned(day, film_of(allowed=200), roads=stones(day))
    assert len(only_stones) == 2

    sand = road(day, 0.1, 0.35, "sand")
    both = planned(day, film_of(allowed=200), roads=[*stones(day), sand])
    assert sorted(unit.beside for unit in both) == [("a", "b"), ("c", "d"), ("f", "g")]


@pytest.mark.parametrize(("given", "maps"), [(14.0, 1), (22.4, 1), (22.5, 2)])
def test_a_map_in_between_only_takes_time_the_whole_route_leaves(given, maps):
    day = outing(8.5, SHARES)
    cut = replace(film_of(allowed=28 + given), map_seconds=given)

    units = planned(day, cut, roads=stones(day))

    assert len(units) == maps
    assert any(unit.options["whole"] for unit in units)


def test_a_way_with_nothing_over_the_bar_keeps_the_whole_route_alone():
    day = outing(8.5, SHARES)
    [unit] = planned(day, film_of(allowed=200), roads=[road(day, 0.45, 0.46)])
    assert "surface" not in unit.options
