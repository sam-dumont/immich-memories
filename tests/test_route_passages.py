"""Where the maps of recorded outings stand in a film, and when there is none."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from itertools import pairwise
from pathlib import Path

import numpy as np
import pytest

from immich_memories.analysis.dynamic.balance import Ask, Room
from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.cost import Level
from immich_memories.analysis.dynamic.cut import CutShot, SettledCut
from immich_memories.analysis.dynamic.fit import fit_units
from immich_memories.analysis.dynamic.route_passages import RoutePassages, route_passages
from immich_memories.analysis.dynamic.rules import need_of
from immich_memories.analysis.dynamic.step import DynamicStep
from immich_memories.analysis.dynamic.timing import PLANNED_BEAT_SECONDS, most_about_outing
from immich_memories.analysis.dynamic.units import PASSAGE, stored_unit
from immich_memories.analysis.structure.group_material import ExtraPicture, GroupMaterial
from immich_memories.route_map.names import ROUTE_ABOVE, ROUTE_TILTED
from immich_memories.route_map.pace import (
    MAP_SECONDS,
    SHORTEST_SECONDS,
    WAIT_SECONDS,
    piece_seconds,
)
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


def about(day):
    """The same outing, on which the shots nobody can place were taken too, before the start."""
    early = tuple(
        RoutePicture(
            f"other-{n}", START.timestamp() - n, When.BEFORE, 0.0, START.timestamp(),
            Confidence.LIKELY, PlacedBy.TIME,
        )
        for n in range(40)
    )  # fmt: skip
    return replace(day, others=(*day.others, *early))


def planned(
    day, *cuts, product="special_day", most=Level.HEAVY, roads=(), more=(), core=True, **film
):
    day = about(day) if core else day
    cut = next(iter(cuts), None)
    context = FilmContext(
        Path(),
        product,
        (),
        ceiling=lambda: most,
        surfaces=lambda lines, sport: Surfaces.under(lines, sport, roads),
        automatic_length=film.pop("automatic", False),
    )
    maker = RoutePassages((day, *more), context, **film)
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


@pytest.mark.parametrize("quick", [True, False])
def test_the_camera_only_rides_along_where_the_ground_is_drawn_quickly(caplog, quick):
    days = [outing(8.5, SHARES)]
    film = FilmContext(
        Path(),
        "special_day",
        (),
        ceiling=lambda: Level.HEAVY,
        maps_can_follow=lambda: quick,
    )

    with caplog.at_level("INFO"):
        maps = [
            unit
            for seed in range(8)
            for unit in RoutePassages(days, film).units(film_of(seed=seed))
        ]

    # Of one way or the other, the map is there, and seen at an angle.
    assert len(maps) == 8 and {unit.effect for unit in maps} == {ROUTE_TILTED}
    assert any(unit.options["follows"] for unit in maps) is quick
    assert ("stands still" in caplog.text) is not quick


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

    assert need.comfortable * 0.6 == pytest.approx(1.5 + 7.5 + 4.5 + 1.5)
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


@pytest.mark.parametrize(("others", "seconds"), [(0, 28), (5, 48)])
def test_a_short_film_about_its_outing_has_its_map_and_every_shot_keeps_its_time(others, seconds):
    """Seven shots are enough: the map goes on top, and nobody gives any of it."""
    day = outing(8.5, SHARES)
    maker = RoutePassages(
        (day,), FilmContext(Path(), "special_day", (), automatic_length=True), one_event=True
    )
    cut = videos(film_of(others=others))
    plan = DynamicStep(7, (maker,)).plan(cut)

    assert cut.seconds == seconds
    assert plan.units and not plan.lengths
    takes = sum(unit.beats for unit in plan.units) * plan.beat_seconds
    assert MAP_SECONDS <= takes <= most_about_outing(cut.seconds)


@pytest.mark.parametrize(
    ("film", "maps"),
    [
        pytest.param({"one_event": True, "automatic": True}, 1, id="one-event"),
        pytest.param({"role": Role.HIGHLIGHTS, "automatic": True}, 1, id="a-trip-of-riding"),
        pytest.param({"one_event": True}, 0, id="a-length-somebody-asked-for"),
        pytest.param({"automatic": True}, 0, id="a-month"),
    ],
)
def test_only_a_film_about_its_outing_at_its_own_length_runs_longer_for_it(film, maps):
    cut = videos(film_of(others=5))
    assert bool(planned(outing(8.5, SHARES), cut, core=False, **film)) == maps


@pytest.mark.parametrize("most_of_its_day", [True, False])
def test_five_of_ten_shots_are_on_the_recording(most_of_its_day):
    day = replace(outing(3, SHARES), most_of_its_day=most_of_its_day)
    cut = film_of("abcde", others=5)
    # The five shots of the race take only 15 of the film's 35 seconds.
    shots = tuple(replace(s, seconds=3.0) if s.asset_id in SHARES else s for s in cut.shots)

    maps = planned(day, replace(cut, shots=shots), one_event=True, automatic=True, core=False)

    assert bool(maps) is most_of_its_day


def test_a_short_walk_does_not_take_over_a_party():
    day = outing(0.25, {name: n / 4 for n, name in enumerate("abcde")})
    cut = videos(film_of("abcde", others=40))

    [walk] = planned(day, cut, one_event=True, automatic=True, core=False)

    assert "piece" not in walk.options and "about_outing" not in walk.options
    assert walk.beats * PLANNED_BEAT_SECONDS <= SHORTEST_SECONDS + 0.1


def test_a_day_mostly_photographed_on_the_way_can_end_with_a_long_speech():
    day = outing(3, SHARES)
    cut = film_of(others=0)
    speech = replace(cut.shots[-1], asset_id="speech", seconds=cut.seconds + 2, moving=True)
    cut = replace(cut, shots=(*cut.shots, speech))

    maps = planned(day, cut, one_event=True, automatic=True, core=False)
    assert len(maps) > 1 and all("piece" in unit.options for unit in maps)
    [brief] = planned(day, cut, one_event=False, automatic=True, core=False)
    assert "piece" not in brief.options and "about_outing" not in brief.options


def test_an_outing_cannot_take_a_film_past_its_length_limit():
    cut = videos(film_of(others=5))
    maker = RoutePassages(
        (outing(8.5, SHARES),),
        FilmContext(Path(), "special_day", (), automatic_length=True),
        one_event=True,
    )
    assert DynamicStep(7, (maker,)).plan(cut).units
    assert not DynamicStep(7, (maker,), may_grow=1.0).plan(cut).units


@pytest.mark.parametrize(("others", "maps"), [(8, 0), (9, 1), (13, 1)])
def test_a_trip_with_an_outing_among_other_things_pays_as_before(others, maps):
    # The whole route gets at most 16% plus three seconds, like a month.
    cut = videos(film_of(others=others))
    units = planned(outing(8.5, SHARES), cut, core=False, role=Role.HIGHLIGHTS, automatic=True)
    assert len(units) == maps


def test_a_film_gets_longer_for_its_map_and_its_photos_keep_their_total_time():
    cut = long_film(others=15)
    maker = RoutePassages((outing(8.5, SHARES),), FilmContext(Path(), "month", ()))
    plan = DynamicStep(7, (maker,)).plan(cut)

    [unit] = plan.units
    assert sum(plan.lengths.get(s.asset_id, s.seconds) for s in cut.shots) == pytest.approx(
        cut.seconds
    )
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


def test_with_time_for_one_map_the_first_named_day_has_it():
    # 68 seconds: a quarter of the film is one map and some.
    first, second, cut = two_days(others=0)

    assert [u.options["day"] for u in planned(first, cut, more=(second,))] == ["2024-05-04"]
    assert [u.options["day"] for u in planned(second, cut, more=(first,))] == ["2024-05-05"]


def test_a_day_with_no_two_shots_in_a_row_leaves_its_time_to_the_next():
    first, second, _ = two_days()
    cut = film_of(("a", "x", "b", *"hijklmn"), others=5)

    assert [u.options["day"] for u in planned(first, cut, more=(second,))] == ["2024-05-05"]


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


def test_all_there_is_to_tell_of_a_day_is_told_on_its_one_map():
    """A race: however much of its ground is worth telling and wherever that lies, one map."""
    day = outing(8.5, SHARES)
    stones = [road(day, *part) for part in ((0.365, 0.395), (0.45, 0.6), (0.64, 0.7))]
    [unit] = planned(day, film_of(), roads=[*stones, road(day, 0.1, 0.35, "sand")])

    assert unit.beside == ("f", "g")
    told = [unit.options[name] for name in ("surface", "second_surface")]
    assert {(each["word"], len(each["stretches"])) for each in told} == {
        ("cobbles", 3),
        ("sand", 1),
    }
    assert unit.options["starts"] < unit.options["ends"]


@pytest.mark.parametrize("product", ["special_day", "trip", "month", "album"])
def test_beside_other_things_an_outing_has_a_shorter_map_whatever_the_film_is_called(product):
    day = outing(8.5, SHARES)
    needs = [planned(day, film_of(), product=product, core=core)[0].needs[0] for core in (0, 1)]

    beside, about = needs
    assert beside.comfortable == beside.least == about.least < about.comfortable


@pytest.mark.parametrize(("days_off", "core"), [(2, True), (5, True), (6, False)])
def test_what_most_of_the_film_shows_is_what_it_is_about(days_off, core):
    """A week on foot with some days off, five shots a day."""
    walked = outing(8.5, {f"walk-{n}": n / 30 for n in range(1, 26)})
    names = [*(f"off-{n}" for n in range(5 * days_off)), *(f"walk-{n}" for n in range(1, 26))]
    cut = film_of(names, others=0)

    [whole] = planned(walked, cut, core=False)
    assert (whole.needs[0].comfortable > whole.needs[0].least) is core


def test_a_way_with_nothing_over_the_bar_keeps_the_whole_route_alone():
    day = outing(8.5, SHARES)
    [unit] = planned(day, film_of(), roads=[road(day, 0.45, 0.46)])
    assert "surface" not in unit.options


def left_out(day, *shares, starred=()):
    """The outing with pictures the film doesn't show, and what it may take of them."""
    names = {f"extra-{n}": share for n, share in enumerate(shares)}
    more = outing(5, names).pictures
    extras = tuple(
        ExtraPicture(
            name, datetime.fromtimestamp(row.at, UTC), "", 0, "a", "period", "",
            n in starred, 1.0, "landscape",
        )
        for n, (name, row) in enumerate(zip(names, more, strict=True))
    )  # fmt: skip
    return replace(day, others=(*day.others, *more)), GroupMaterial(extras=extras)


def stops(day, material, *, cut=None, **more):
    """The pictures the marker stops for, with the share of the way each was taken at."""
    day = about(day) if more.pop("core", True) else day
    context = FilmContext(Path(), "special_day", (), ceiling=lambda: Level.HEAVY)
    plan = DynamicStep(7, (RoutePassages((day,), context),), material).plan(cut or film_of())
    [unit] = [unit for unit in plan.units if unit.kind == PASSAGE]
    placed = {row.asset_id: row.share for row in day.others}
    return unit, [placed[key] for key in unit.extra]


def test_a_map_the_film_is_about_stops_for_three_pictures_at_different_places():
    unit, shares = stops(*left_out(outing(5, SHARES), 0.2, 0.22, 0.5, 0.8))
    assert shares == [0.2, 0.5, 0.8]
    assert not set(unit.extra) & set(SHARES)
    seconds = need_of(unit, PLANNED_BEAT_SECONDS).comfortable * PLANNED_BEAT_SECONDS
    assert seconds == pytest.approx(MAP_SECONDS + 3 * WAIT_SECONDS)


def test_a_starred_picture_is_shown_before_another_of_the_same_place():
    unit, _ = stops(*left_out(outing(5, SHARES), 0.2, 0.22, starred=[1]))
    assert unit.extra == ("extra-1",)


def test_beside_other_things_a_map_stops_once():
    day, material = left_out(outing(5, SHARES), 0.2, 0.5, 0.8)
    assert len(stops(day, material, core=False)[1]) == 1


def test_without_the_time_a_map_stops_less_often_or_not_at_all():
    day, material = left_out(outing(5, SHARES), 0.2, 0.5, 0.8)
    found = [len(stops(day, material, cut=film_of(others=n))[1]) for n in (6, 9, 40)]
    assert found == sorted(found) and found[0] == 0 and found[-1] == 3


def test_a_picture_the_checks_did_not_let_through_is_never_shown():
    day, _ = left_out(outing(5, SHARES), 0.2, 0.5)
    assert not stops(day, GroupMaterial())[1]


def test_a_map_that_lost_a_picture_is_that_much_shorter():
    unit, _ = stops(*left_out(outing(5, SHARES), 0.2, 0.5, 0.8))
    film = fit_units(film_of(), [unit], PLANNED_BEAT_SECONDS, {unit.extra[1]})
    [row] = film.effects
    assert row.unit.extra == (unit.extra[0], unit.extra[2]) and row.unit.key == unit.key
    assert row.seconds <= MAP_SECONDS + 2 * WAIT_SECONDS + 0.1


def test_the_plan_says_when_a_picture_was_taken_and_never_where():
    unit, _ = stops(*left_out(outing(5, SHARES), 0.4))
    assert stored_unit(unit) == unit
    assert set(unit.pictures[0].options) == {"at"}


def test_when_time_is_short_the_stops_go_first_then_the_still_end_and_then_the_map():
    """At a length somebody asked for. The way is ridden as slowly on all of them."""
    day, material = left_out(about(outing(5, SHARES)), 0.2, 0.5, 0.8)
    context = FilmContext(Path(), "special_day", (), ceiling=lambda: Level.HEAVY)
    found = []
    for others in range(40):
        cut = film_of(others=others)
        plan = DynamicStep(7, (RoutePassages((day,), context),), material).plan(cut)
        film = fit_units(cut, plan.units, PLANNED_BEAT_SECONDS)
        rows = [(row.seconds, len(row.unit.extra)) for row in film.effects]
        found.append(rows[0] if rows else (0.0, 0))
    lengths = [round(seconds - many * WAIT_SECONDS, 3) for seconds, many in found]
    assert found[0] == (0.0, 0) and found[-1][1] == 3
    assert [many for _, many in found] == sorted(many for _, many in found)
    # Only a map without a stop has a shorter end, and never under what it takes to read it.
    assert all(
        length >= MAP_SECONDS - 0.01
        for length, (_, many) in zip(lengths, found, strict=True)
        if many
    )
    assert min(length for length in lengths if length) >= SHORTEST_SECONDS - 0.01
    assert any(SHORTEST_SECONDS <= length < MAP_SECONDS for length in lengths)


def test_every_outing_of_a_trip_has_its_map_before_one_of_them_stops_for_more():
    first, material = left_out(outing(5, SHARES), 0.2, 0.5, 0.8)
    later = outing(5, {f"b-{name}": share for name, share in SHARES.items()})
    second = replace(later, day=DAY + timedelta(days=1))
    cut = film_of((*SHARES, *(f"b-{name}" for name in SHARES)), others=10)
    context = FilmContext(Path(), "trip", (), ceiling=lambda: Level.HEAVY)
    units = DynamicStep(7, (RoutePassages((first, second), context),), material).plan(cut).units
    maps = [unit for unit in units if unit.kind == PASSAGE]
    assert [unit.options["day"] for unit in maps] == [str(DAY), str(second.day)]
    assert not any(unit.extra for unit in maps)


def test_an_asked_length_its_pictures_leave_free_is_there_for_the_map():
    cut = videos(film_of(others=0))
    asked = {"core": False, "one_event": True}
    unit, *_ = planned(outing(5, SHARES), replace(cut, allowed_seconds=60.0), **asked)
    assert unit.options["about_outing"] == pytest.approx(60 - cut.seconds)
    assert not planned(outing(5, SHARES), replace(cut, allowed_seconds=cut.seconds + 5), **asked)


def test_two_photos_at_the_same_place_can_hold_the_map_of_the_whole_way():
    assert planned(outing(5, {"a": 0.0, "b": 0.0}), film_of(("a", "b")))


RACED = {"start": 0.0, "a": 0.1, "b": 0.12, "c": 0.4, "d": 0.7, "medal": 1.0}


def journey(shares=None, *, order=None, others=0, allowed=0.0, automatic=True, hours=5):
    day = outing(hours, shares or RACED)
    cut = videos(film_of(order or tuple(shares or RACED), others=others, allowed=allowed))
    # The opening pictures belong to this outing too, even without a position on the route.
    units = planned(day, cut, one_event=True, automatic=automatic)
    return day, cut, units


def test_the_map_of_an_event_comes_back_and_goes_on_from_where_it_stopped():
    _, _, units = journey(others=8)

    # "a" and "b" were taken close together, and play one after the other where the next stop is.
    assert [unit.beside for unit in units] == [
        ("start", "a"),
        ("b", "c"),
        ("c", "d"),
        ("d", "medal"),
    ]
    pieces = [unit.options["piece"] for unit in units]
    assert pieces[0]["since"] is None and pieces[-1]["until"] is None
    for one, two in pairwise(pieces):
        assert one["until"] == two["since"] is not None
    assert [piece["number"] for piece in pieces] == [0, 1, 2, 3]
    # One camera for all of them. It goes on from the marker, and a shot opens at its own place.
    assert len({unit.options["seed"] for unit in units}) == 1
    assert not any(unit.options["follows"] for unit in units)
    assert all(unit.options["starts"] is None for unit in units)
    opens = [unit.options["ends"] for unit in units]
    assert opens == [*(START.timestamp() + share * 5 * 3600 for share in (0.1, 0.4, 0.7)), None]


@pytest.mark.parametrize("missing", [0, 1, -1])
def test_a_missing_piece_never_leaves_a_jump_or_half_a_route_in_the_film(missing):
    _, cut, units = journey(others=8)
    units.pop(missing)

    film = fit_units(cut, units, PLANNED_BEAT_SECONDS)

    assert not film.effects
    assert film.left_out == len(units)
    assert [key for row in film.sequence for key in row.shots] == [s.asset_id for s in cut.shots]


@pytest.mark.parametrize("proposing", [True, False])
def test_a_lost_stop_leaves_no_gap_in_the_map_and_keeps_every_shot(proposing):
    _, cut, units = journey(others=8)
    units[1] = replace(units[1], beside=("start", "medal"))

    kept, offered = ([], units) if proposing else (units, [])
    film = fit_units(cut, kept, PLANNED_BEAT_SECONDS, proposed=offered)

    assert not film.effects
    assert film.left_out == len(units)
    assert [key for row in film.sequence for key in row.shots] == [s.asset_id for s in cut.shots]


def test_a_broken_map_leaves_an_unrelated_join_alone():
    from tests.test_dynamic_fit import join

    _, cut, units = journey(others=8)
    transition = join("other-0", "other-1")

    film = fit_units(cut, [transition, *units[1:]], PLANNED_BEAT_SECONDS)

    assert [row.unit for row in film.effects] == [transition]


def _lengths(units):
    return [unit.beats * PLANNED_BEAT_SECONDS for unit in units]


def test_a_piece_of_the_map_is_longer_the_more_of_the_way_it_covers():
    day, _, units = journey(others=8)
    line = day.pieces[0].line
    moments = [unit.options["piece"]["until"] or line.end for unit in units]
    shares = np.diff([0.0, *((at - line.start) / (line.end - line.start) for at in moments)])
    for unit, share, seconds in zip(units, shares, _lengths(units), strict=True):
        assert seconds >= piece_seconds(share, last=unit is units[-1]) - 0.01
        # The marker is never faster than on a map of the whole way at once.
        assert seconds - piece_seconds(0.0, last=unit is units[-1]) + 3 >= 7.5 * share
    assert len({round(seconds, 1) for seconds in _lengths(units)}) > 2


@pytest.mark.parametrize("others", [0, 2, 8])
def test_the_map_takes_less_of_an_event_than_its_pictures(others):
    _, cut, units = journey(others=others)
    assert units and sum(_lengths(units)) <= cut.seconds + 0.01


def test_with_less_time_the_map_comes_back_less_often_and_each_time_as_long():
    counts = []
    for free in (60, 45, 35, 25, 14):
        _, cut, units = journey(others=8, allowed=60 + free, automatic=False)
        assert all(seconds >= 6.5 for seconds in _lengths(units))
        counts.append(len(units))
    assert counts == sorted(counts, reverse=True)
    assert counts[0] == 4 and counts[-1] <= 1


def test_the_map_stops_at_the_last_shot_when_the_film_ends_on_the_way():
    day, cut, units = journey({"start": 0.0, "a": 0.2, "b": 0.4, "c": 0.6}, others=8)
    assert len(units) == 3
    assert units[-1].beside == ("b", "c")
    assert units[-1].options["piece"]["until"] == day.pictures[-1].at
    # Even here a missing last piece must leave the film without a map.
    assert not fit_units(cut, units[:-1], PLANNED_BEAT_SECONDS).effects


@pytest.mark.parametrize("share", [0.9, 0.95])
def test_the_map_finishes_when_the_last_shot_is_close_to_the_finish(share):
    _, _, units = journey({"start": 0.0, "a": 0.2, "b": 0.4, "c": share}, others=8)
    assert units[-1].beside == ("b", "c")
    assert units[-1].options["piece"]["until"] is None


def test_the_map_finishes_before_the_first_shot_after_the_finish():
    _, cut, units = journey(others=8)
    assert units[-1].beside == ("d", "medal")
    assert units[-1].options["piece"]["until"] is None
    saved = [stored_unit(unit) for unit in units]
    film = fit_units(cut, saved, PLANNED_BEAT_SECONDS)
    assert [row.unit for row in film.effects] == saved


def test_a_card_after_the_last_shot_of_the_way_leaves_the_finish_for_the_next_gap():
    day, cut, _ = journey(RACED | {"later": 1.0}, others=8)
    *early, medal, later = cut.shots
    cut = replace(cut, shots=(*early, replace(medal, card="location_1"), later))
    units = planned(day, cut, one_event=True, automatic=True)
    assert units[-1].beside == ("medal", "later")
    assert units[-1].options["piece"]["until"] is None


def test_an_event_without_shots_on_the_way_has_its_map_in_one_piece():
    [unit] = journey({"start": 0.0, "medal": 1.0})[2]
    assert "piece" not in unit.options


def test_a_shot_out_of_order_never_sends_the_map_back():
    units = journey({**RACED, "late": 0.3}, order=("start", "a", "c", "late", "d", "medal"))[2]
    moments = [unit.options["piece"]["until"] for unit in units[:-1]]
    assert moments == sorted(moments) and ("c", "late") not in [unit.beside for unit in units]


def test_each_group_opens_where_its_first_shot_was_taken():
    """The marker waits for the pictures instead of running past them."""
    shares = {"start": 0.0, "a": 0.17, "b": 0.2, "c": 0.23, "d": 0.47, "e": 0.5, "f": 0.53}
    shares |= {"g": 0.77, "h": 0.8, "i": 0.83, "medal": 1.0}
    _, cut, units = journey(shares)

    stops = [
        (unit.options["piece"]["until"] - START.timestamp()) / (5 * 3600) for unit in units[:-1]
    ]
    assert stops == pytest.approx([0.17, 0.47, 0.77])
    assert [unit.beside[1] for unit in units] == ["a", "d", "g", "medal"]


@pytest.mark.parametrize("seed", range(6))
def test_the_marker_meets_each_opening_shot_and_never_outruns_the_others(seed):
    rng = np.random.default_rng(seed)
    places = np.sort(rng.uniform(0.02, 0.97, int(rng.integers(2, 14))))
    shares = {f"p{n}": float(share) for n, share in enumerate(places)}
    _, cut, units = journey({"start": 0.0, **shares, "medal": 1.0}, others=4)

    gone, maps = 0.0, {unit.beside[1]: unit for unit in units}
    if len(units) < 2:
        return
    for shot in cut.shots:
        if unit := maps.get(shot.asset_id):
            until = unit.options["piece"]["until"]
            gone = 1.0 if until is None else (until - START.timestamp()) / (5 * 3600)
            if until is not None:
                assert gone == pytest.approx(shares[shot.asset_id])
        if shot.asset_id in shares:
            assert gone <= shares[shot.asset_id] + 1e-4


def test_a_day_of_many_shots_is_planned_at_once():
    shares = {f"p{n}": 0.01 + 0.97 * n / 80 for n in range(80)}
    _, cut, units = journey({"start": 0.0, **shares, "medal": 1.0})
    assert len(units) > 4 and sum(_lengths(units)) <= cut.seconds


@pytest.mark.parametrize(
    ("samples", "place", "expected"),
    [(0.5, "near", True), (2, "near", False), (0.5, "away", False), (0.5, "absent", False)],
)
@pytest.mark.parametrize("at_start", [True, False])
def test_a_picture_within_one_sample_of_an_endpoint_needs_its_place(
    at_start, samples, place, expected
):
    day = outing(5, {"a": 0.02, "b": 0.06, "c": 0.11, "d": 0.15})
    line = day.pieces[-1].line
    interval = line.times[-1] - line.times[-2]
    endpoint = 0 if at_start else -1
    moment = line.start - samples * interval if at_start else line.end + samples * interval
    taken = datetime.fromtimestamp(moment, tz=UTC)
    here = line.latitudes[endpoint], line.longitudes[endpoint]
    places = {"near": here, "away": (here[0] + 1, here[1]), "absent": None}
    picture = CutShot(
        "endpoint",
        4.0,
        place=places[place],
        facts={"taken": taken.isoformat()},
    )
    cut = film_of("abcd", others=4)
    shots = (picture, *cut.shots) if at_start else (*cut.shots, picture)

    units = planned(day, replace(cut, shots=shots), one_event=True, automatic=True, core=False)

    assert bool(units) is expected
