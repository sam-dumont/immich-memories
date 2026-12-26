"""Which photos of a film move onto a route map, and which extra pictures join them."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta, timezone

import pytest

from immich_memories.analysis.dynamic import route_maps as maker_module
from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.cost import Machine
from immich_memories.analysis.dynamic.cut import CutShot, SettledCut
from immich_memories.analysis.dynamic.fit import fit_units
from immich_memories.analysis.dynamic.route_maps import RouteMaps
from immich_memories.analysis.dynamic.timing import PLANNED_BEAT_SECONDS
from immich_memories.analysis.dynamic.units import stored_unit
from immich_memories.analysis.structure.group_material import (
    SCENERY,
    ExtraPicture,
    GroupMaterial,
)
from immich_memories.route_map.motion import STILL_S, Moments
from immich_memories.tracks.events import Event, EventEvidence, EventShot
from immich_memories.tracks.outings import Special
from immich_memories.tracks.pictures import Confidence, PlacedBy, RoutePicture, When
from immich_memories.tracks.routes import FilmRoutes, Role, RouteDay, RoutePiece, TrackPart
from immich_memories.tracks.rules import SportFamily
from tests.route_map.scenes import winding

START = datetime(2024, 5, 4, 8, tzinfo=UTC)
LINE = winding(12)
LONG = float(LINE.times[-1] - LINE.times[0])


def on_way(name, share, *, days=0, placed_by=PlacedBy.TIME_AND_PLACE, taken=None, **more):
    at = START.timestamp() + days * 86400 + share * LONG
    return RoutePicture(
        name, taken or at, When.ON_THE_WAY, share, at, Confidence.SURE, placed_by, **more
    )


def route_day(chosen=(), others=(), *, days=0, event=None):
    when = date(2024, 5, 4) + timedelta(days=days)
    line = LINE.shifted(START.timestamp() + days * 86400 - LINE.start)
    piece = RoutePiece(when, line, TrackPart("t", 0.0, line.start, line.end))
    return RouteDay(
        when, (piece,), SportFamily.RIDE, line.metres, line.climb,
        event=event, pictures=tuple(chosen), others=tuple(others),
    )  # fmt: skip


def shot(name, share=None, *, days=0, **more):
    taken = START + timedelta(days=days, seconds=(share or 0) * LONG)
    return CutShot(name, 4.0, taken_at=taken.replace(tzinfo=None), **more)


def extra(name, who="", zone=UTC):
    taken = START.astimezone(zone)
    return ExtraPicture(name, taken, "", 0, "", "moment", who, False, 0.5, "landscape")


def film(*shots, extras=(), seed=7):
    # Enough other photos to give time to a map.
    before = [shot(f"before-{n}", days=n - 30) for n in range(20)]
    after = [shot(f"after-{n}", days=n + 30) for n in range(20)]
    return SettledCut(
        (*before, *shots, *after), 5.0, 2.0, seed=seed,
        beat_seconds=PLANNED_BEAT_SECONDS, material=GroupMaterial(extras=tuple(extras)),
    )  # fmt: skip


def made(maker, cut):
    return [stored_unit(unit) for unit in maker.units(cut)]


def shown(unit):
    return [(row.asset_id, row.role) for row in unit.pictures]


ONE = [on_way("a", 0.2), on_way("b", 0.6)]


def test_the_photos_on_the_route_move_onto_its_map():
    cut = film(shot("a", 0.2), shot("b", 0.6), shot("later", 0, days=1))
    units = made(RouteMaps(FilmRoutes(Role.SINGLE_OUTING, (route_day(ONE),))), cut)

    assert shown(units[0]) == [("a", "chosen"), ("b", "chosen")]
    assert shown(units[1]) == [("a", "chosen")]
    fitted = fit_units(cut, units, PLANNED_BEAT_SECONDS)
    assert [row.unit.effect for row in fitted.effects] == ["route-map"]
    # The plan names a day and a look, never a place.
    assert units[0].options.keys() == {"day", "look", "colour", "closes"}
    assert json.dumps(dict(units[0].options)).count(".") == 0


@pytest.mark.parametrize("count", [1, 2, 3, 4, 5])
@pytest.mark.parametrize("length", ["least", "comfortable"])
def test_every_picture_stands_still_for_two_seconds_even_in_a_tight_film(count, length):
    chosen = [on_way(f"p{n}", 0.1 + 0.15 * n) for n in range(count)]
    cut = film(*(shot(f"p{n}", 0.1 + 0.15 * n) for n in range(count)))
    event = Event(None, EventEvidence.CAPTIONS)
    [unit, *_] = made(
        RouteMaps(FilmRoutes(Role.HIGHLIGHTS, (route_day(chosen, event=event),))), cut
    )

    assert len(unit.pictures) == count
    need = unit.needs[0]
    scale = getattr(need, length) / need.comfortable * PLANNED_BEAT_SECONDS
    moments = Moments.of(
        [row.enters * scale for row in unit.pictures],
        unit.leaves * scale,
        getattr(need, length) * PLANNED_BEAT_SECONDS,
    )
    still = [goes - enters for enters, goes in zip(moments.enters, moments.goes, strict=True)]
    assert min(still) >= STILL_S - 1e-6
    assert moments.enters[0] >= 1.7
    assert moments.seconds - moments.rests >= 0.9


def test_a_starred_photo_stays_a_shot_and_extra_ones_tell_the_route_beside_it():
    day = route_day([on_way("star", 0.1)], [on_way("x", 0.4), on_way("y", 0.8)])
    cut = film(shot("star", 0.1, favourite=True), extras=[extra("x"), extra("y")])
    [unit] = made(RouteMaps(FilmRoutes(Role.SINGLE_OUTING, (day,))), cut)

    assert (unit.at, unit.anchor) == ("after", "star")
    assert shown(unit) == [("x", "extra"), ("y", "extra")]
    assert len(fit_units(cut, [unit], PLANNED_BEAT_SECONDS).effects) == 1


def test_extra_ones_from_before_the_starred_photo_come_before_it():
    day = route_day([on_way("star", 0.9)], [on_way("x", 0.2), on_way("y", 0.6)])
    cut = film(shot("star", 0.9, favourite=True), extras=[extra("x"), extra("y")])
    [unit] = made(RouteMaps(FilmRoutes(Role.SINGLE_OUTING, (day,))), cut)

    assert (unit.at, unit.anchor) == ("before", "star")
    assert shown(unit) == [("x", "extra"), ("y", "extra")]
    assert len(fit_units(cut, [unit], PLANNED_BEAT_SECONDS).effects) == 1


@pytest.mark.parametrize("hours", [-9, 2, 11])
def test_extra_pictures_are_dated_by_the_clock_where_they_were_taken(hours):
    zone = timezone(timedelta(hours=hours))
    day = route_day([on_way("star", 0.1)], [on_way("x", 0.4), on_way("y", 0.8)])
    star = shot("star", favourite=True)
    local = START + timedelta(seconds=0.1 * LONG, hours=hours)
    star = replace(star, taken_at=local.replace(tzinfo=None))
    cut = film(star, extras=[extra("x", zone=zone), extra("y", zone=zone)])
    [unit] = made(RouteMaps(FilmRoutes(Role.SINGLE_OUTING, (day,))), cut)

    assert (unit.at, shown(unit)) == ("after", [("x", "extra"), ("y", "extra")])
    since = datetime.fromisoformat(unit.pictures[0].taken_at) - star.taken_at
    assert since.total_seconds() == pytest.approx(0.3 * LONG, abs=0.001)


def test_a_journey_gives_its_time_to_the_story_and_cost_only_breaks_ties():
    counts = [1, 1, 3, 1, 2, 1, 1]
    # Every day of a journey is somewhere new: that makes none of them special.
    ordinary = (Special.NEW_PLACE, Special.MOVED_ON)
    special = {3: (Special.HIGH_FOR_THEM, Special.HIGHEST), 5: (Special.MOST_PICTURES,)}
    days, shots = [], []
    for number, count in enumerate(counts):
        names = [f"d{number}-{n}" for n in range(count)]
        day = route_day(
            [on_way(name, 0.2 + 0.2 * n, days=number) for n, name in enumerate(names)],
            [on_way(f"x{number}", 0.9, days=number)],
            days=number,
        )
        days.append(replace(day, special=(*ordinary, *special.get(number, ()))))
        shots += [shot(name, 0.2 + 0.2 * n, days=number) for n, name in enumerate(names)]
    cut = film(*shots, extras=[extra(f"x{number}") for number in range(len(counts))])
    units = made(RouteMaps(FilmRoutes(Role.CENTRE, tuple(days))), cut)

    firsts = list(dict.fromkeys(unit.options["day"][-2:] for unit in units))
    # The arrival, the start, the highest day, the one with most pictures; then the day whose
    # three photos pay for their map; the last two cost the same, the farther one goes first.
    assert firsts == ["10", "04", "07", "09", "06", "05", "08"]
    # Each day's map costs the film time; an extra picture would take it from another day.
    assert not any(unit.extra for unit in units)


def test_only_extra_pictures_the_film_vetted_are_used():
    day = route_day(ONE, [on_way("vetted", 0.4), on_way("refused", 0.8)])
    cut = film(shot("a", 0.2), shot("b", 0.6), extras=[extra("vetted")])
    maker = RouteMaps(FilmRoutes(Role.SINGLE_OUTING, (day,)))

    assert set(maker.extra_pictures) == {"vetted", "refused"}
    units = made(maker, cut)
    assert shown(units[0]) == [("a", "chosen"), ("vetted", "extra"), ("b", "chosen")]
    assert all("refused" not in dict(shown(unit)) for unit in units)
    assert len(fit_units(cut, units, PLANNED_BEAT_SECONDS).effects) == 1


def test_a_photographers_late_export_goes_by_the_route_and_not_by_its_file():
    hours_late = START.timestamp() + 10 * 3600
    official = on_way(
        "official", 0.4, placed_by=PlacedBy.PLACE, taken=hours_late, shows=EventShot.COURSE
    )
    day = route_day(ONE, [official], event=Event(None, EventEvidence.PHOTOGRAPHERS))
    cut = film(shot("a", 0.2), shot("b", 0.6), shot("evening", 1.1), extras=[extra("official")])
    units = made(RouteMaps(FilmRoutes(Role.SINGLE_OUTING, (day,))), cut)

    assert shown(units[0])[1] == ("official", "extra")
    assert fit_units(cut, units, PLANNED_BEAT_SECONDS).effects[0].unit.extra == ("official",)


def test_at_most_one_extra_picture_without_anybody():
    others = [on_way(name, share) for name, share in (("s1", 0.35), ("s2", 0.8), ("who", 0.95))]
    cut = film(
        shot("a", 0.2),
        extras=[extra("s1", SCENERY), extra("s2", SCENERY), extra("who", "them")],
    )  # fmt: skip
    [unit, *_] = made(RouteMaps(FilmRoutes(Role.SINGLE_OUTING, (route_day(ONE[:1], others),))), cut)
    assert sum(row.asset_id in {"s1", "s2"} for row in unit.pictures) == 1


def test_a_video_or_a_card_between_two_photos_splits_the_day():
    maker = RouteMaps(FilmRoutes(Role.SINGLE_OUTING, (route_day(ONE),)))
    video = film(shot("a", 0.2), shot("v", 0.4, moving=True), shot("b", 0.6))
    card = film(shot("a", 0.2), shot("b", 0.6, card="location_1"))
    for cut in (video, card):
        units = made(maker, cut)
        assert [len(unit.pictures) for unit in units] == [1]
        assert len(fit_units(cut, units, PLANNED_BEAT_SECONDS).effects) == 1


def test_a_journey_is_told_day_by_day_and_only_its_last_map_closes():
    days = [route_day([on_way(f"d{n}", 0.5, days=n)], days=n) for n in range(3)]
    cut = film(*(shot(f"d{n}", 0.5, days=n) for n in range(3)))
    units = made(RouteMaps(FilmRoutes(Role.CENTRE, tuple(days))), cut)

    # The one that ends on the whole journey is the last to go when time is short.
    assert [unit.options["day"] for unit in units] == ["2024-05-06", "2024-05-04", "2024-05-05"]
    assert [unit.options["closes"] for unit in units] == [True, False, False]
    looks = [unit.options["look"] for unit in (*units[1:], units[0])]
    assert looks[0] != looks[1] != looks[2]


def test_the_same_film_gets_the_same_maps_and_an_event_comes_first():
    event = route_day(
        [on_way("race", 0.5, days=2)], days=2, event=Event(None, EventEvidence.CAPTIONS)
    )
    maker = RouteMaps(FilmRoutes(Role.HIGHLIGHTS, (route_day(ONE), event)))
    cut = film(shot("a", 0.2), shot("b", 0.6), shot("race", 0.5, days=2))

    assert made(maker, cut) == made(maker, cut)
    assert shown(made(maker, cut)[0]) == [("race", "chosen")]


def test_a_holiday_gets_one_map_of_the_outing_that_stood_out():
    plain, climb = (
        route_day([on_way(f"{day}-{n}", 0.2 + 0.2 * n, days=day) for n in range(4)], days=day)
        for day in (0, 2)
    )
    climb = replace(climb, special=(Special.NEW_PLACE, Special.HIGH_FOR_THEM))
    cut = film(*(shot(f"{day}-{n}", 0.2 + 0.2 * n, days=day) for day in (0, 2) for n in range(4)))

    units = made(RouteMaps(FilmRoutes(Role.HIGHLIGHTS, (plain, climb))), cut)

    assert {unit.options["day"] for unit in units} == {"2024-05-06"}
    assert len(fit_units(cut, units, PLANNED_BEAT_SECONDS).effects) == 1
    # A modest one: the film is about the holiday.
    assert len(units[0].pictures) == 3


def test_a_route_without_pictures_outside_the_film_asks_for_none():
    assert RouteMaps(FilmRoutes(Role.SINGLE_OUTING, (route_day(ONE),))).extra_pictures is None


def test_no_picture_on_the_route_no_map():
    maker = RouteMaps(FilmRoutes(Role.SINGLE_OUTING, (route_day([], [on_way("x", 0.4)]),)))
    assert made(maker, film(shot("a", 0.2), extras=[extra("x")])) == []


def test_photos_another_effect_took_are_left_alone():
    maker = RouteMaps(FilmRoutes(Role.SINGLE_OUTING, (route_day(ONE),)))
    cut = replace(film(shot("a", 0.2), shot("b", 0.6)), taken=frozenset({"a"}))
    assert [shown(unit) for unit in made(maker, cut)] == [[("b", "chosen")]]


@pytest.mark.parametrize(
    ("machine", "effects"),
    [(Machine.CPU, {"route-map"}), (Machine.GPU, {"route-map", "route-map-tilted"})],
)
def test_only_a_machine_with_the_power_for_it_gets_the_tilted_map(
    monkeypatch, tmp_path, machine, effects
):
    routes = FilmRoutes(Role.SINGLE_OUTING, (route_day(ONE),))
    # WHY: what the film's run saved, and the owner's folder of recordings.
    monkeypatch.setattr(maker_module, "load_film_routes", lambda *_: routes)
    monkeypatch.setattr(maker_module, "track_library", lambda: None)
    maker = maker_module.route_maps(FilmContext(tmp_path, "trip", (), machine=lambda: machine))
    assert maker is not None

    films = [made(maker, film(*(shot(n, s) for n, s in (("a", 0.2), ("b", 0.6))), seed=seed))
             for seed in range(12)]  # fmt: skip

    units = [unit for film in films for unit in film]
    assert {unit.effect for unit in units} == effects
    assert all((unit.options["look"] == "follow") == ("tilted" in unit.effect) for unit in units)
