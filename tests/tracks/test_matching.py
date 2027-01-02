"""Which recordings a film finds: by time, confirmed by place, on the right clock, once."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import numpy as np
import pytest
import sqlalchemy as sa

from immich_memories.db import open_store
from immich_memories.db.tables import track_files
from immich_memories.timeperiod import DateRange
from immich_memories.tracks.clocks import PictureFix
from immich_memories.tracks.files import Span
from immich_memories.tracks.library import TrackLibrary
from immich_memories.tracks.matching import match_tracks, outing_of_the_day, standout_outings
from immich_memories.tracks.outings import Special, outings_in
from immich_memories.tracks.routes import day_record
from immich_memories.tracks.rules import SportFamily
from immich_memories.tracks.saved_routes import day_from_record, load_film_routes
from immich_memories.tracks.standing_out import History
from tests.tracks.outings import OFFICIAL, PHONE, days, film, keep, loop, out, photos
from tests.tracks.synthetic import LAT, LON, START, Fix, fit, gpx, north, ride


@pytest.fixture
def tracks(tmp_path) -> TrackLibrary:
    library = TrackLibrary(tmp_path / "tracks")
    library.ensure_folder()
    return library


def test_a_photographed_day_out_is_matched_by_itself(tracks):
    walk = out(25)
    keep(tracks, "day", walk)

    routes, tally = match_tracks(tracks, film(photos(walk, 30)))

    assert (tally.found, tally.used, tally.not_used) == (1, 1, {})
    (day,) = routes.days
    assert day.day == date(2024, 6, 1)
    assert day.metres == pytest.approx(25_000, rel=0.01)
    assert day.pieces[0].line.metres == pytest.approx(25_000, rel=0.01)


@pytest.mark.parametrize(("on_the_way", "most"), [(22, True), (20, False), (5, False)])
def test_the_walk_counts_against_all_forty_pictures_of_the_day(tracks, on_the_way, most):
    walk = out(2)
    keep(tracks, "walk", walk, "walking")
    along = photos(walk, on_the_way)
    party = photos(out(1, at_km=20, hour=4), 40 - on_the_way, name="party")
    shown = frozenset(p.asset_id for p in along[:5] + party[:5])

    routes, _ = match_tracks(tracks, replace(film(along + party), is_one_event=True, shown=shown))

    (day,) = routes.days
    assert day.pictures_taken == on_the_way
    assert day.most_of_its_day is most


def test_pictures_back_at_the_hotel_do_not_make_it_a_ride_day(tracks):
    route = loop(120, kmh=24)
    keep(tracks, "ride", route, "cycling")
    along = photos(route, 20)
    end = route[-1].time.timestamp()
    hotel = [
        PictureFix(f"hotel-{i}", end + (3 + 6 * i / 119) * 3600, 0, (LAT, LON), PHONE)
        for i in range(120)
    ]
    recorded = outings_in(tracks.refresh().tracks)
    day = film(along + hotel)

    assert standout_outings(tracks, recorded, day) == {}
    found = standout_outings(tracks, recorded, replace(day, is_one_event=True))
    assert found[START.date()].members == {p.asset_id for p in along}
    assert outing_of_the_day(tracks, recorded, day, START.date()) is None


def test_a_known_photographers_export_counts_three_hours_late_but_not_six(tracks):
    route = loop(120, kmh=24)
    keep(tracks, "ride", route, "cycling")
    along = photos(route, 20)
    late = [
        PictureFix(f"export-{h}", route[-1].time.timestamp() + h * 3600, 0, (LAT, LON), OFFICIAL)
        for h in (3, 6)
    ]
    recorded = outings_in(tracks.refresh().tracks)
    day = replace(film(along + late), is_one_event=True)

    outing = standout_outings(tracks, recorded, day)[START.date()]

    assert outing.members == {p.asset_id for p in [*along, late[0]]}


def test_somebody_elses_ride_during_my_pictures_is_not_mine(tracks):
    keep(tracks, "ride", out(25))
    noon = (START + timedelta(hours=1)).timestamp()
    elsewhere = PictureFix("a", noon, 0, (north(-90_000), LON), PHONE)
    unplaced = PictureFix("b", noon, camera=PHONE)

    assert match_tracks(tracks, film([elsewhere], trip=True))[1].not_used == {
        "pictures_taken_elsewhere": 1
    }
    assert match_tracks(tracks, film([unplaced]))[1].not_used == {"pictures_without_location": 1}


def test_a_run_from_home_is_not_part_of_somebody_elses_trip(tracks):
    keep(tracks, "run", out(8, kmh=10), "running")
    away = PictureFix("a", (START + timedelta(days=1)).timestamp(), 0, (north(30_000), LON), PHONE)

    _, tally = match_tracks(tracks, film([away], window=days(6), trip=True, home=(LAT, LON)))

    assert tally.not_used == {"no_pictures_during_it": 1}


def test_a_recording_outside_the_period_is_not_counted(tracks):
    keep(tracks, "last-year", ride(start=START - timedelta(days=365), hours=5))

    _, tally = match_tracks(tracks, film(photos(out(25), 30)))

    assert (tally.files, tally.found) == (1, 0)


def test_a_drive_the_watch_took_for_a_ride_is_no_ride(tracks):
    keep(tracks, "motorway", out(200, kmh=110), "cycling")

    routes, _ = match_tracks(tracks, film(photos(out(200, kmh=110), 40)))

    assert [day.sport for day in routes.days] == [SportFamily.OTHER]


@pytest.mark.parametrize("late", [2 * 3600.0, -5.5 * 3600, 47 * 60.0])
def test_a_camera_on_another_clock_is_found_out(tracks, late):
    walk = out(25)
    keep(tracks, "day", walk)

    routes, tally = match_tracks(tracks, film(photos(walk, 30, late=late), window=days(6)))

    assert (tally.used, tally.clock_corrected) == (1, 1)
    assert routes.pieces[0].part.clock_difference == pytest.approx(late, abs=60)
    assert len(routes.days[0].pictures) == 30


def test_pictures_of_one_spot_never_move_a_clock(tracks):
    """The café the walk came past: its pictures agree with each other and prove nothing."""
    walk = out(25)
    keep(tracks, "day", walk)
    cafe = walk[200]
    taken = [
        PictureFix(
            str(i), cafe.time.timestamp() + 7 * 3600 + 30 * i, 0, (cafe.lat, cafe.lon), PHONE
        )
        for i in range(30)
    ]

    assert match_tracks(tracks, film(taken, window=days(6)))[1].used == 0


def test_two_people_on_the_same_outing_give_one_route(tracks):
    """The companion started a little later, twenty metres to the side."""
    mine = out(25)
    theirs = [Fix(f.time, f.lat, f.lon + 2e-4) for f in mine[10:]]
    keep(tracks, "mine", mine)
    keep(tracks, "theirs", theirs)

    routes, tally = match_tracks(tracks, film(photos(mine, 30)))

    assert (tally.found, tally.used) == (2, 1)
    assert tally.not_used == {"same_outing_recorded_twice": 1}
    assert len(routes.pieces) == 1


def test_every_file_of_a_day_is_a_piece_of_its_own(tracks):
    """The watch was off between the two files: no line may say how that stretch went."""
    morning, afternoon = out(12), out(12, at_km=12.9, hour=4)
    second = out(20, day=2, at_km=25)
    keep(tracks, "morning", morning)
    (tracks.folder / "afternoon.fit").write_bytes(fit(afternoon, sport=17))
    keep(tracks, "second", second)
    taken = photos(morning, 5) + photos(afternoon, 5) + photos(second, 5)

    routes, tally = match_tracks(tracks, film(taken, window=days(2), trip=True))

    assert tally.used == 3
    assert [piece.day.day for piece in routes.pieces] == [1, 1, 2]
    assert len({piece.part.track_id for piece in routes.pieces}) == 3
    assert max(float(piece.line.steps().max()) for piece in routes.pieces) < 200
    assert [round(piece.line.metres, -2) for piece in routes.pieces] == [12_000, 12_000, 20_000]
    shares = [picture.share for picture in routes.days[0].pictures]
    assert shares == sorted(shares) and shares[4] < 0.5 < shares[5]


def lunch_between(*, minutes: float, metres: float = 0, sport: str = "cycling"):
    """A ride of 30 and one of 25 kilometres, with a break of that long, that far apart."""
    morning = out(30, kmh=20)
    pause = 1.5 + minutes / 60
    return morning, out(25, kmh=20, hour=pause, at_km=30 + metres / 1000)


def test_an_outing_recorded_in_pieces_is_judged_as_one(tracks):
    """Each piece is an ordinary ride; together they are the longest of the year."""
    for number in range(15):
        keep(tracks, f"usual-{number}", out(32, day=-number - 2, kmh=20), "cycling")
    morning, afternoon = lunch_between(minutes=60)
    keep(tracks, "morning", morning, "cycling")
    keep(tracks, "afternoon", afternoon, "cycling")
    taken = photos(morning, 14, name="am") + photos(afternoon, 14, name="pm")

    routes, tally = match_tracks(tracks, film(taken))

    (day,) = routes.days
    assert (tally.found, tally.used) == (1, 1)
    assert Special.LONG_FOR_THEM in day.special
    assert day.metres == pytest.approx(55_000, rel=0.01)
    # Drawn as two lines: nobody recorded the way to lunch.
    assert [round(piece.line.metres, -3) for piece in day.pieces] == [30_000, 25_000]
    shares = [picture.share for picture in sorted(day.pictures, key=lambda p: p.at)]
    assert shares[13] < 30 / 55 < shares[14]


EASY_RIDE = (9, 16, 110)
RACE = (40, 34, 228)


def record_parts(tracks, *parts, sport="cycling"):
    """Kilometres, km/h and watts for each recording, with a quarter hour between them."""
    at_km = hour = 0.0
    recorded = []
    for km, kmh, watts in parts:
        fixes = out(km, kmh=kmh, hour=hour, at_km=at_km)
        fixes = [replace(f, watts=watts, bpm=0) for f in fixes]
        data = gpx(fixes, sport=sport, metres=abs(km) * 1000, seconds=km / kmh * 3600)
        tracks.add(data, f"part-{len(recorded)}.gpx")
        recorded.append(fixes)
        at_km += km
        hour += km / kmh + 0.25
    return recorded


@pytest.mark.parametrize(
    ("parts", "picture_before", "late"),
    [
        pytest.param((EASY_RIDE, RACE), False, 0, id="warm-up"),
        pytest.param((EASY_RIDE, RACE), True, 0, id="photographed-warm-up"),
        pytest.param((RACE, EASY_RIDE), False, 0, id="ride-home"),
        pytest.param((EASY_RIDE, RACE, EASY_RIDE), False, 0, id="warm-up-and-cool-down"),
        pytest.param((EASY_RIDE, RACE), False, 3600, id="camera-an-hour-ahead"),
    ],
)
def test_only_the_race_counts(tracks, parts, picture_before, late):
    recorded = record_parts(tracks, *parts)
    race = recorded[parts.index(RACE)]
    taken = photos(race, 12, late=late)
    if picture_before:
        taken += photos(recorded[0], 1)

    routes, _ = match_tracks(tracks, replace(film(taken), is_one_event=True))

    (day,) = routes.days
    assert [round(piece.line.metres / 1000) for piece in day.pieces] == [40]
    assert day.metres == 40_000
    assert day.pieces[0].line.start == race[0].time.timestamp() + late
    assert day.pieces[0].part.clock_difference == late


@pytest.mark.parametrize(
    ("race_pictures", "reason"),
    [(0, "pictures_taken_elsewhere"), (1, "same_outing_recorded_twice")],
)
def test_only_pictures_on_the_race_count_against_an_overlapping_run(tracks, race_pictures, reason):
    warm_up, race = record_parts(tracks, EASY_RIDE, RACE)
    run = out(10, kmh=10, hour=1, at_km=100)
    keep(tracks, "run", run, "running")
    taken = photos(warm_up, 6) + photos(race, race_pictures) + photos(run, 5)

    routes, tally = match_tracks(tracks, replace(film(taken), is_one_event=True))

    (day,) = routes.days
    assert (day.sport, day.pictures_taken) == (SportFamily.RUN, 5)
    assert tally.not_used == {reason: 1}


@pytest.mark.parametrize(
    ("first", "second", "sport", "one_event"),
    [
        pytest.param((7.5, 5, None), (12, 5.1, None), "hiking", True, id="hike"),
        pytest.param((142, 20, None), (147, 27.8, None), "cycling", True, id="long-ride"),
        pytest.param((9, 16, 260), RACE, "cycling", True, id="hard-climb"),
        pytest.param(EASY_RIDE, (-9, -34, 228), "cycling", True, id="there-and-back"),
        pytest.param(EASY_RIDE, RACE, "cycling", False, id="longer-film"),
    ],
)
def test_both_parts_stay(tracks, first, second, sport, one_event):
    _, last = record_parts(tracks, first, second, sport=sport)

    routes, _ = match_tracks(tracks, replace(film(photos(last, 12)), is_one_event=one_event))

    (day,) = routes.days
    assert len(day.pieces) == 2
    assert day.metres == (first[0] + abs(second[0])) * 1000


@pytest.mark.parametrize(
    ("minutes", "metres", "second_sport"),
    [(125, 0, "cycling"), (60, 900, "cycling"), (60, 0, "hiking")],
)
def test_another_outing_is_another_outing(tracks, minutes, metres, second_sport):
    morning, afternoon = lunch_between(minutes=minutes, metres=metres)
    keep(tracks, "morning", morning, "cycling")
    keep(tracks, "afternoon", afternoon, second_sport)

    assert len(outings_in(tracks.refresh().tracks)) == 2


def test_two_people_who_both_stopped_for_lunch_are_two_outings(tracks):
    morning, afternoon = lunch_between(minutes=60)
    for name, later in (("one", 0), ("two", 90)):
        for part, fixes in (("am", morning), ("pm", afternoon)):
            moved = [Fix(f.time + timedelta(seconds=later), f.lat, f.lon) for f in fixes]
            keep(tracks, f"{name}-{part}", moved, "cycling")

    found = outings_in(tracks.refresh().tracks)

    assert [round(outing.span.metres, -3) for outing in found] == [55_000, 55_000]


def test_a_hole_in_the_recording_is_not_drawn_across(tracks):
    whole = out(25)
    keep(tracks, "tunnel", whole[:200] + whole[300:])

    routes, _ = match_tracks(tracks, film(photos(whole, 40)))

    assert len(routes.pieces) == 2
    assert max(float(p.line.steps().max()) for p in routes.pieces) < 1000


def test_a_route_is_drawn_from_the_door_to_the_door(tracks):
    laps = loop(20)
    keep(tracks, "loop", laps)

    routes, _ = match_tracks(tracks, film(photos(laps, 40), home=(LAT, LON)))

    (piece,) = routes.pieces
    assert len(piece.line) == len(laps)
    first = min(routes.days[0].pictures, key=lambda picture: picture.at)
    assert routes.days[0].place_of(first) is not None


@pytest.mark.parametrize("wanted", [1, 2])
def test_a_night_out_belongs_to_both_days_it_touches(tracks, wanted):
    """Out at nine in the evening, back at three."""
    night = out(25, hour=13)
    keep(tracks, "night", night)
    before, after = photos(night[:300], 25, name="before"), photos(night[400:], 25, name="after")
    window = DateRange(datetime(2024, 6, wanted), datetime(2024, 6, wanted, 23, 59, 59))

    routes, _ = match_tracks(tracks, film(before if wanted == 1 else after, window=window))
    assert [day.day.day for day in routes.days] == [wanted]

    routes, _ = match_tracks(tracks, film(before + after, window=days(3)))
    (day,) = routes.days
    assert [each.day for each in day.days] == [1, 2]


def test_a_day_is_the_one_on_the_pictures_clock(tracks):
    """23:00 UTC on 31 May, eight hours further east, is the morning of 1 June."""
    early = ride(start=datetime(2024, 5, 31, 23, 0, tzinfo=UTC), hours=5, kmh=5)
    keep(tracks, "early", early)

    routes, tally = match_tracks(tracks, film(photos(early, 30, zone=8 * 3600.0)))

    assert tally.used == 1
    assert [day.day for day in routes.days] == [date(2024, 6, 1)]


def test_a_move_between_two_pictures_is_cut_from_the_line(tracks):
    walk = out(25)
    keep(tracks, "day", walk)
    routes, _ = match_tracks(tracks, film(photos(walk, 30)))

    (move,) = routes.between(START + timedelta(hours=1), START + timedelta(hours=2))

    assert move.metres == pytest.approx(5_000, rel=0.02)
    assert routes.between(START - timedelta(hours=2), START - timedelta(hours=1)) == ()


def test_a_saved_way_to_move_nobody_knows_any_more_is_told_in_the_general_way(tracks, tmp_path):
    walk = out(25)
    keep(tracks, "day", walk)
    routes, _ = match_tracks(tracks, film(photos(walk, 30)))
    record = day_record(routes.days[0]) | {"sport": "motor"}

    again = day_from_record(record, [(piece.line, piece.part) for piece in routes.pieces])

    assert again.sport is SportFamily.OTHER


def test_an_old_cut_leaves_the_subject_of_the_film_to_its_shots(tracks):
    walk = out(25)
    keep(tracks, "day", walk)
    routes, _ = match_tracks(tracks, film(photos(walk, 30)))
    record = day_record(routes.days[0])
    record.pop("most_of_its_day", None)

    again = day_from_record(record, [(piece.line, piece.part) for piece in routes.pieces])

    assert again.most_of_its_day is False


def test_saved_routes_hold_no_position_and_read_back_the_same(tracks, tmp_path):
    walk = out(25)
    keep(tracks, "day", walk)
    taken = photos(walk, 30)
    captions = {fix.asset_id: "A runner crossing the finish line" for fix in taken}
    routes, _ = match_tracks(tracks, film(taken, captions=captions))
    cut = tmp_path / "cut"
    routes.save(cut)

    (saved,) = cut.iterdir()
    assert "-30." not in saved.read_text() and "-29." not in saved.read_text()
    again = load_film_routes(cut, tracks)
    assert again.role == routes.role
    assert np.array_equal(again.pieces[0].line.latitudes, routes.pieces[0].line.latitudes)
    for name in (
        "day",
        "days",
        "sport",
        "special",
        "event",
        "event_checked",
        "pictures",
        "pictures_taken",
        "most_of_its_day",
        "metres",
        "climb",
    ):
        assert getattr(again.days[0], name) == getattr(routes.days[0], name)

    tracks.delete(routes.pieces[0].part.track_id)
    assert load_film_routes(cut, tracks).days == ()
    assert load_film_routes(tmp_path / "older-cut", tracks).days == ()


def test_a_day_climbs_what_its_files_say_and_nothing_once_one_is_gone(tracks, tmp_path):
    morning, afternoon = out(10), out(10, at_km=10, hour=3)
    for name, fixes, climb in (("morning", morning, 240), ("afternoon", afternoon, 100)):
        (tracks.folder / f"{name}.gpx").write_bytes(gpx(fixes, sport="hiking", climb=climb))

    routes, _ = match_tracks(tracks, film(photos(morning + afternoon, 30)))
    routes.save(tmp_path)

    (day,) = routes.days
    assert day.climb == 340
    assert load_film_routes(tmp_path, tracks).days[0].climb == 340
    tracks.delete(routes.pieces[1].part.track_id)
    (rest,) = load_film_routes(tmp_path, tracks).days
    assert (len(rest.pieces), rest.climb) == (1, None)


def test_a_day_is_high_only_when_its_climb_is_known():
    low, unknown = Span(0, 1, 9e3, "hiking", climb=120), Span(2, 3, 9e3, "hiking")
    high = replace(low, start=4, end=5, climb=900)
    history = History([low, unknown, high] * 9)

    assert [history.is_high(span) for span in (low, unknown, high)] == [False, False, True]


def test_the_same_files_and_pictures_give_the_same_routes(tracks):
    for number in range(4):
        keep(tracks, str(number), ride(hours=5, lon=LON + number * 1e-4, kmh=5 + number / 100))
    pictures = photos(ride(hours=5, kmh=5), 30)

    first, _ = match_tracks(tracks, film(pictures))
    with open_store().begin() as connection:
        connection.execute(sa.delete(track_files))
    second, _ = match_tracks(tracks, film(list(reversed(pictures))))

    assert first.pieces and [p.part for p in first.pieces] == [p.part for p in second.pieces]


def test_a_route_prints_no_position(tracks):
    walk = out(25)
    keep(tracks, "day", walk)
    routes, tally = match_tracks(tracks, film(photos(walk, 30), home=(north(-9000), LON)))

    assert routes.days
    said = repr((routes, tally, film(photos(walk, 3), home=(LAT, LON))))
    assert "-29." not in said and "-30." not in said


def test_pictures_the_film_does_not_show_are_kept_apart(tracks):
    walk = out(25)
    keep(tracks, "day", walk)
    taken = photos(walk, 30)

    routes, _ = match_tracks(tracks, replace(film(taken), shown=frozenset({taken[3].asset_id})))

    assert [picture.asset_id for picture in routes.days[0].pictures] == [taken[3].asset_id]
    assert routes.days[0].pictures_taken == 30
    others = routes.days[0].others
    assert {picture.asset_id for picture in others} == {p.asset_id for p in taken} - {
        taken[3].asset_id
    }
    assert all(0 < picture.share < 1 and picture.confidence for picture in others)
