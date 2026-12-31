"""Where the maps of recorded outings stand in a film, and when there is none."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from immich_memories.analysis.dynamic.balance import Ask, Room
from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.cost import Level
from immich_memories.analysis.dynamic.cut import CutShot, SettledCut
from immich_memories.analysis.dynamic.fit import fit_units
from immich_memories.analysis.dynamic.route_passages import RoutePassages, route_passages
from immich_memories.analysis.dynamic.step import DynamicStep
from immich_memories.analysis.dynamic.units import PASSAGE
from immich_memories.route_map.names import ROUTE_ABOVE, ROUTE_TILTED
from immich_memories.route_map.roads import Road
from immich_memories.route_map.stretches import Surfaces
from immich_memories.tracks.events import Event, EventEvidence
from immich_memories.tracks.line import Line
from immich_memories.tracks.outings import Special
from immich_memories.tracks.pictures import Confidence, PlacedBy, RoutePicture, When
from immich_memories.tracks.routes import FilmRoutes, Role, RouteDay, RoutePiece, TrackPart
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


def film_of(names=tuple(SHARES), *, slots=(), seed=7, days=0, others=40, allowed=0.0):
    """Shots of four seconds: `others` nobody can place, then these."""
    names = (*(f"other-{n}" for n in range(others)), *names)
    shots = tuple(
        CutShot(
            name, 4.0, taken_at=datetime(2024, 5, 4, 9) + timedelta(days=days * n),
            slot=next((slot for slot in slots if name in slot), ()),
        )
        for n, name in enumerate(names)
    )  # fmt: skip
    return SettledCut(shots, 7.5, allowed_seconds=allowed, seed=seed)


def planned(day, *cuts, product="special_day", most=Level.HEAVY, roads=(), more=()):
    cut = next(iter(cuts), None)
    context = FilmContext(
        Path(),
        product,
        (),
        ceiling=lambda: most,
        surfaces=lambda lines, sport: Surfaces.under(lines, sport, roads),
    )
    maker = RoutePassages((day, *more), context)
    units = DynamicStep(7, (maker,)).plan(cut or film_of()).units
    return [unit for unit in units if unit.kind == PASSAGE]


def beside(day, cut=None, **more):
    """The two shots its map stands between, None without a map."""
    units = planned(day, *([cut] if cut else []), **more)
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


@pytest.mark.parametrize(("shots", "maps"), [(11, 1), (10, 0)])
@pytest.mark.parametrize("free", [0, 60])
def test_a_short_film_has_no_map_however_much_its_cut_left_free(shots, maps, free):
    """Of a film of 40 seconds a map would be more than a quarter."""
    names = tuple("abcdefghijkl"[-shots:])
    shares = {name: (n + 1) / 13 for n, name in enumerate(names)}
    cut = film_of(names, others=0, allowed=4 * shots + free)
    assert len(planned(outing(8.5, shares), cut)) == maps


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


@pytest.mark.parametrize("product", ["special_day", "month", "year_in_review", "trip", "album"])
def test_an_outing_has_its_map_whatever_the_film_is(product):
    cut = film_of() if product in {"special_day", "album"} else long_film()
    assert beside(outing(8.5, SHARES), cut, product=product) == ("f", "g")


def long_film(others=27, **more):
    """The outing at the end of a longer film, as full as it was allowed to be."""
    cut = film_of(others=others, **more)
    return replace(cut, allowed_seconds=cut.seconds)


def test_a_film_gets_longer_for_its_map_and_its_photos_are_seen_as_long_as_before():
    cut = long_film(others=15)
    maker = RoutePassages((outing(8.5, SHARES),), FilmContext(Path(), "month", ()))
    plan = DynamicStep(7, (maker,)).plan(cut)

    [unit] = plan.units
    assert not plan.lengths
    assert 0 < unit.beats * plan.beat_seconds <= cut.seconds * 0.16


def test_a_film_of_an_asked_length_pays_its_map_with_a_little_of_each_photo():
    # 88 seconds, of which the photos have 11 to give: two less than the map takes at least. The
    # cut left the rest unused.
    cut = long_film(others=15)
    cut = replace(cut, allowed_seconds=cut.seconds + 3)
    maker = RoutePassages((outing(8.5, SHARES),), FilmContext(Path(), "month", ()))
    plan = DynamicStep(7, (maker,), may_grow=0.0).plan(cut)

    [unit] = plan.units
    seconds = {shot.asset_id: shot.seconds for shot in cut.shots} | dict(plan.lengths)
    # Every photo is still there, none is shorter than the app ever holds one.
    assert len(seconds) == len(cut.shots)
    assert min(seconds.values()) >= cut.shortest_photo
    length = sum(seconds.values()) + unit.beats * plan.beat_seconds
    assert length <= cut.allowed_seconds + 0.1
    # Without them the length stays as asked, and there is no map.
    full = replace(cut, allowed_seconds=cut.seconds)
    assert not DynamicStep(7, (maker,), may_grow=0.0).plan(full).units


def test_a_month_of_a_minute_has_the_map_of_its_one_outing():
    assert beside(outing(8.5, SHARES), long_film(others=6), product="month") == ("f", "g")


def videos(cut):
    return replace(cut, shots=tuple(replace(shot, moving=True) for shot in cut.shots))


def test_a_film_that_can_not_pay_has_no_map():
    # Videos give nothing: 60 seconds may grow by 12.6, less than a map takes with 64.
    day = outing(8.5, SHARES)

    assert beside(day, videos(long_film(others=8)), product="month") is None
    assert beside(day, videos(long_film(others=9)), product="month") == ("f", "g")


def test_what_a_map_may_make_a_film_longer_by_is_not_for_its_groups():
    cut = videos(long_film(others=43))  # 200 seconds: 8% are 16, and 16% are 32.
    group = Ask(20.0, 20.0, 0, 0)
    route = Ask(13.0, 14.0, 5, 5, passage=True)

    def pays(**asked):
        return Room(cut, asked, ()).pays

    assert not pays(group=group)
    assert not pays(group=group, route=route)
    assert pays(group=replace(group, seconds=16.0), route=route)
    # Together they stay within the one limit.
    assert not pays(group=replace(group, seconds=16.0), route=replace(route, seconds=16.1))


@pytest.mark.parametrize(
    ("others", "whole_map", "seconds", "whether"),
    # 64 seconds: 16% are 10.24, and three more are a map. Of 60 they are not.
    # A map that isn't of the whole way, or longer than it has to be, gets none of them.
    [
        (9, 13.0, 13.0, True),
        (9, 13.2, 13.2, True),
        (8, 13.0, 13.0, False),
        (9, 13.0, 13.1, False),
        (9, 0.0, 10.5, False),
    ],
)
def test_a_short_film_runs_a_few_seconds_longer_for_the_shortest_map(
    others, whole_map, seconds, whether
):
    cut = videos(long_film(others=others))

    def pays(**asked):
        return Room(cut, asked, ()).pays

    assert pays(route=Ask(seconds, 14.0, 5, 5, passage=True, whole_map=whole_map)) is whether
    # Those seconds are for the map: a group gets none of them.
    assert not pays(group=Ask(seconds, 14.0, 0, 4))


def test_a_map_in_a_short_film_stands_with_a_faster_song_too():
    """The same beats are fewer seconds then."""
    cut = videos(long_film(others=9))
    [unit] = planned(outing(8.5, SHARES), cut, product="month")

    for beat in (0.6, 0.5):
        assert [row.unit.key for row in fit_units(cut, [unit], beat).effects] == [unit.key]


def test_a_map_the_length_already_paid_makes_a_film_no_longer():
    cut = videos(long_film(others=43))
    paid = replace(cut, allowed_seconds=cut.seconds + 14)
    asked = {"route": Ask(14.0, 14.0, 5, 5, passage=True)}

    assert Room(paid, asked, ()).most_extra == pytest.approx(14 + 16)


def test_a_longer_film_has_no_second_map_of_one_outing():
    day = outing(8.5, SHARES)
    [unit] = planned(day, long_film(others=90), product="month", roads=stones(day))

    assert unit.options["whole"]


def test_the_maps_of_a_longer_film_take_a_quarter_of_it_at_most():
    first = outing(8.5, SHARES)
    days = [later(first, n, [f"{n}{name}" for name in SHARES]) for n in range(1, 9)]
    names = [name for day in days for name in (p.asset_id for p in day.pictures)]
    cut = film_of(names, others=0)
    cut = replace(cut, shots=tuple(replace(shot, seconds=5.0) for shot in cut.shots))

    # 280 seconds of photos, and 84 of maps.
    assert len(planned(days[0], cut, more=days[1:], product="trip")) == 6


def test_a_film_without_a_recording_has_no_maker_of_maps(tmp_path):
    assert route_passages(FilmContext(tmp_path, "month", ())) is None


def later(day, days, names, **more):
    """The same outing on another day, with pictures of its own."""
    pictures = tuple(
        replace(picture, asset_id=name) for picture, name in zip(day.pictures, names, strict=True)
    )
    return replace(day, day=DAY + timedelta(days=days), pictures=pictures, **more)


def two_days(*, others=40):
    first = outing(8.5, SHARES)
    second = later(first, 1, "hijklmn")
    cut = film_of(("x", *SHARES, "y", *"hijklmn", "z"), others=others)
    return first, second, cut


def test_every_day_that_stood_out_has_its_own_map_between_two_of_its_shots():
    first, second, cut = two_days()
    units = planned(first, cut, more=(second,))

    assert {unit.options["day"]: unit.beside for unit in units} == {
        "2024-05-04": ("f", "g"),
        "2024-05-05": ("m", "n"),
    }
    assert all(unit.options["whole"] for unit in units)


def test_with_time_for_one_map_the_first_named_day_has_it():
    # 68 seconds: a quarter of the film is one map and some.
    first, second, cut = two_days(others=0)

    assert [u.options["day"] for u in planned(first, cut, more=(second,))] == ["2024-05-04"]
    assert [u.options["day"] for u in planned(second, cut, more=(first,))] == ["2024-05-05"]


def test_a_day_with_no_two_shots_in_a_row_leaves_its_time_to_the_next():
    first, second, _ = two_days()
    cut = film_of(("a", "x", "b", *"hijklmn"), others=5)

    assert [u.options["day"] for u in planned(first, cut, more=(second,))] == ["2024-05-05"]


def test_every_day_has_its_whole_way_before_one_has_a_second_map():
    # 100 seconds: a quarter of the film is two whole ways, and too little for a third map.
    first, second, cut = two_days(others=8)

    units = planned(first, cut, more=(second,), roads=stones(first))

    assert [unit.options["whole"] for unit in units] == [True, True]


def test_no_map_stands_beside_a_card():
    day, cut = outing(8.5, SHARES), film_of()
    *_, f, g = cut.shots
    carded = replace(cut, shots=(*cut.shots[:-1], replace(g, card="location_1")))
    assert beside(day, carded) == ("e", "f")


def test_an_event_comes_first_then_what_stood_out_then_the_most_photographed():
    plain = outing(8.5, SHARES)
    new = later(plain, 1, SHARES, special=(Special.NEW_PLACE, Special.MOVED_ON))
    photographed = later(plain, 2, SHARES, pictures_taken=40)
    longest = later(plain, 3, SHARES, special=(Special.LONGEST,))
    event = later(plain, 4, SHARES, event=Event(EventEvidence.CAPTIONS))

    routes = FilmRoutes(Role.HIGHLIGHTS, (plain, new, photographed, longest, event))

    assert routes.most_special_first == (event, longest, photographed, plain, new)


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
    maker = RoutePassages([day], FilmContext(Path(), "special_day", ()))
    [one], [two] = (list(maker.units(film_of(seed=seed))) for seed in (1, 2))
    assert one.options["seed"] != two.options["seed"]
    assert one.options["leans"] != two.options["leans"]


@pytest.mark.parametrize(
    ("most", "effect"), [(Level.HEAVY, ROUTE_TILTED), (Level.MEDIUM, ROUTE_ABOVE)]
)
def test_a_machine_without_a_graphics_chip_looks_from_above(most, effect):
    assert {unit.effect for unit in planned(outing(8.5, SHARES), most=most)} == {effect}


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
        planned(day, film_of(), roads=stones(day)),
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
    only_stones = planned(day, film_of(), roads=stones(day))
    assert len(only_stones) == 2

    sand = road(day, 0.1, 0.35, "sand")
    both = planned(day, film_of(), roads=[*stones(day), sand])
    assert sorted(unit.beside for unit in both) == [("a", "b"), ("c", "d"), ("f", "g")]


@pytest.mark.parametrize(("others", "maps"), [(9, 1), (20, 2)])
def test_a_map_in_between_only_takes_time_the_whole_route_leaves(others, maps):
    day = outing(8.5, SHARES)

    units = planned(day, film_of(others=others), roads=stones(day))

    assert len(units) == maps
    assert any(unit.options["whole"] for unit in units)


def test_a_way_with_nothing_over_the_bar_keeps_the_whole_route_alone():
    day = outing(8.5, SHARES)
    [unit] = planned(day, film_of(), roads=[road(day, 0.45, 0.46)])
    assert "surface" not in unit.options
