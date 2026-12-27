"""What the recordings are to a film: the journey itself, a few outings, one day, or nothing."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from immich_memories.timeperiod import DateRange
from immich_memories.tracks.clocks import PictureFix
from immich_memories.tracks.library import TrackLibrary
from immich_memories.tracks.matching import match_tracks
from immich_memories.tracks.outings import Special
from immich_memories.tracks.routes import Role
from tests.tracks.outings import PHONE, days, film, keep, loop, out, photos
from tests.tracks.synthetic import Fix, fit


@pytest.fixture
def tracks(tmp_path) -> TrackLibrary:
    library = TrackLibrary(tmp_path / "tracks")
    library.ensure_folder()
    return library


def trip(tracks, outings: list[list[Fix]], *, length: int, sport="hiking", pictures=25, **more):
    """The routes of a trip film with these outings, pictures on each and on its last day."""
    taken = [picture for fixes in outings for picture in photos(fixes, pictures)]
    first = photos(out(1), 3, name="first")
    last = photos(out(1, day=length, hour=14), 3, name="last", placed=False)
    for number, fixes in enumerate(outings):
        keep(tracks, str(number), fixes, sport)
    return match_tracks(tracks, film([*first, *taken, *last], window=days(length), trip=True))


def days_of(routes) -> list[int]:
    return [day.day.day for day in routes.days]


# --- The journey is the route ---


def test_a_hike_from_place_to_place_is_the_centre_and_every_day_counts(tracks):
    walk = [out(18, day=d, at_km=18 * (d - 1)) for d in range(1, 6)]

    routes, tally = trip(tracks, walk, length=5, pictures=3)

    assert routes.role is Role.CENTRE
    assert days_of(routes) == [1, 2, 3, 4, 5]
    assert tally.used == 5
    assert all(Special.MOVED_ON in day.special for day in routes.days)


def test_bikepacking_is_the_centre_too(tracks):
    ride = [out(80, day=d, at_km=80 * (d - 1), kmh=16) for d in range(1, 5)]

    assert trip(tracks, ride, length=4, sport="cycling")[0].role is Role.CENTRE


def test_a_walk_every_day_from_the_same_hotel_is_not_the_centre(tracks):
    walks = [loop(12, day=d) for d in range(1, 8)]

    routes, tally = trip(tracks, walks, length=7)

    assert routes.role is Role.HIGHLIGHTS
    assert len(routes.days) == 2
    assert tally.not_used == {"others_stood_out_more": 5}


def test_hikes_from_place_to_place_with_a_car_in_between_are_not_a_journey(tracks):
    """A road trip: each day a walk over a pass, a hundred kilometres from the last."""
    walks = [out(12, day=d, at_km=100 * d) for d in range(1, 6)]

    assert trip(tracks, walks, length=5)[0].role is Role.HIGHLIGHTS


def test_a_rest_day_in_the_middle_keeps_the_journey(tracks):
    walk = [out(18, day=d, at_km=18 * n) for n, d in enumerate((1, 2, 4, 5))]

    routes, _ = trip(tracks, walk, length=5)

    assert routes.role is Role.CENTRE
    assert days_of(routes) == [1, 2, 4, 5]


def test_a_loop_day_in_the_middle_belongs_to_the_journey(tracks):
    walk = [
        out(18, day=1),
        out(18, day=2, at_km=18),
        loop(10, day=3, at_km=36),
        out(18, day=4, at_km=36),
    ]

    routes, _ = trip(tracks, walk, length=4)

    assert routes.role is Role.CENTRE
    assert days_of(routes) == [1, 2, 3, 4]


def test_a_train_between_two_halves_keeps_the_journey(tracks):
    walk = [out(18, day=d, at_km=at) for d, at in ((1, 0), (2, 18), (3, 120), (4, 138))]

    routes, _ = trip(tracks, walk, length=4)

    assert routes.role is Role.CENTRE
    assert days_of(routes) == [1, 2, 3, 4]


def test_a_watch_that_stopped_early_does_not_break_the_journey(tracks):
    """The second day was 28 km; the watch gave up after 22."""
    walk = [
        out(18, day=1),
        out(22, day=2, at_km=18),
        out(18, day=3, at_km=23.5 + 22),
        out(18, day=4, at_km=63.5),
    ]

    assert trip(tracks, walk, length=4)[0].role is Role.CENTRE


def test_a_journey_of_two_days_is_one_when_it_is_the_whole_trip(tracks):
    walk = [out(18, day=1), out(18, day=2, at_km=18)]

    assert trip(tracks, walk, length=2)[0].role is Role.CENTRE


def test_two_days_on_the_way_in_a_week_are_not_the_centre(tracks):
    walk = [out(18, day=3), out(18, day=4, at_km=18)]

    assert trip(tracks, walk, length=7)[0].role is Role.HIGHLIGHTS


def test_a_stray_picture_does_not_break_the_journey(tracks):
    """One camera had the wrong month."""
    walk = [out(18, day=d, at_km=18 * (d - 9)) for d in (9, 10, 11)]
    stray = photos(out(1, day=1), 1, name="stray", placed=False)
    taken = [picture for fixes in walk for picture in photos(fixes, 5)]
    for number, fixes in enumerate(walk):
        keep(tracks, str(number), fixes)

    routes, _ = match_tracks(tracks, film([*stray, *taken], window=days(28), trip=True))

    assert routes.role is Role.CENTRE


def test_a_journey_in_one_file_that_never_stopped_is_several_days(tracks):
    """Three days in the hills with the watch on, nights included."""
    whole = [*out(20, kmh=2, hour=1)]
    for day in (2, 3):
        slept = whole[-1].time
        until = whole[0].time + timedelta(days=day - 1)
        tent = [
            Fix(slept + timedelta(minutes=m), whole[-1].lat, whole[-1].lon) for m in range(1, 840)
        ]
        whole += [fix for fix in tent if fix.time < until]
        whole += out(20, kmh=2, hour=1, day=day, at_km=20 * (day - 1))
    keep(tracks, "all-of-it", whole)

    routes, tally = match_tracks(tracks, film(photos(whole, 60), window=days(3), trip=True))

    assert routes.role is Role.CENTRE
    assert days_of(routes) == [1, 2, 3]
    assert tally.used == 3


def test_a_short_journey_in_a_long_holiday_is_not_the_centre(tracks):
    walk = [out(18, day=d, at_km=18 * d) for d in (5, 6, 7)]

    assert trip(tracks, walk, length=14)[0].role is Role.HIGHLIGHTS


def test_the_runs_before_setting_off_are_not_the_journey(tracks):
    before = [loop(8, day=1, kmh=10), loop(8, day=2, kmh=10)]
    walk = [out(18, day=d, at_km=18 * (d - 3)) for d in (3, 4, 5, 6)]

    routes, tally = trip(tracks, [*before, *walk], length=6)

    assert routes.role is Role.CENTRE
    assert days_of(routes) == [3, 4, 5, 6]
    assert tally.not_used == {"outside_the_journey": 2}


# --- A few outings of a holiday ---


def test_a_holiday_keeps_the_few_that_stood_out_and_says_why(tracks):
    outings = [
        loop(8, day=1),
        loop(9, day=3, at_km=200),
        loop(22, day=5, at_km=400),
        loop(7, day=6, at_km=200),
    ]
    taken = [*photos(outings[0], 60), *photos(outings[1], 21), *photos(outings[2], 40)]
    taken += [*photos(outings[3], 22), *photos(out(1, day=8, hour=14), 1, placed=False)]
    for number, fixes in enumerate(outings):
        keep(tracks, str(number), fixes)

    routes, tally = match_tracks(tracks, film(taken, window=days(8), trip=True))

    assert days_of(routes) == [1, 5]
    assert Special.MOST_PICTURES in routes.days[0].special
    assert {Special.LONGEST, Special.LONG_FOR_THEM, Special.NEW_PLACE} <= set(
        routes.days[1].special
    )
    assert tally.not_used == {"others_stood_out_more": 2}
    assert set(routes.special_days) == {day.day for day in routes.days}


def test_a_stroll_with_many_pictures_needs_no_map(tracks):
    routes, tally = trip(tracks, [loop(2, day=2, kmh=2)], length=5, pictures=70)

    assert (routes.role, routes.days) == (Role.NONE, ())
    assert tally.not_used == {"short": 1}


def test_a_long_walk_nobody_photographed_needs_no_map(tracks):
    routes, tally = trip(tracks, [loop(20, day=2)], length=5, pictures=6)

    assert routes.days == ()
    assert tally.not_used == {"few_pictures_on_it": 1}


def test_there_is_one_map_a_day_and_three_at_most(tracks):
    walks = [loop(8, day=day) for day in range(1, 15)]
    second = loop(8, day=1, hour=5)

    routes, _ = trip(tracks, [*walks, second], length=14)

    assert len(routes.days) == 3
    assert all(len({p.part.track_id for p in day.pieces}) == 1 for day in routes.days)


# --- One day outside a trip ---


def usual(tracks, count: int = 12, km: float = 10, sport: str = "running") -> None:
    """A person's ordinary outings, all over the place, in the month before."""
    for number in range(count):
        fixes = out(km + number / 10, day=-number - 2, at_km=40 * number, kmh=10)
        keep(tracks, f"usual-{number}", fixes, sport)


def test_an_outing_long_for_this_person_is_a_day_worth_a_map(tracks):
    usual(tracks)
    long = out(18, kmh=10)
    keep(tracks, "long", long, "running")

    routes, _ = match_tracks(tracks, film(photos(long, 30)))

    assert routes.role is Role.SINGLE_OUTING
    assert Special.LONG_FOR_THEM in routes.days[0].special


def test_the_same_distance_is_ordinary_for_somebody_who_always_runs_it(tracks):
    usual(tracks, km=17.5)
    keep(tracks, "again", out(18, kmh=10), "running")

    routes, tally = match_tracks(tracks, film(photos(out(18, kmh=10), 30)))

    assert routes.days == ()
    assert tally.not_used == {"ordinary_outing": 1}


def test_with_few_files_long_is_simply_long(tracks):
    keep(tracks, "short", loop(8), "hiking")
    assert match_tracks(tracks, film(photos(loop(8), 30)))[1].used == 0

    keep(tracks, "long", loop(18, day=2), "hiking")
    taken = photos(loop(18, day=2), 30)
    assert match_tracks(tracks, film(taken, window=days(3)))[1].used == 1


def test_a_long_ride_done_every_week_is_a_routine(tracks):
    for week in range(1, 8):
        keep(tracks, f"week-{week}", loop(90, day=1 - 7 * week, kmh=25), "cycling")
    keep(tracks, "today", loop(90, kmh=25), "cycling")

    _, tally = match_tracks(tracks, film(photos(loop(90, kmh=25), 30)))

    assert tally.not_used == {"routine_outing": 1}


def test_a_commute_the_watch_calls_one_is_never_a_map(tracks):
    far = out(85, kmh=25)
    (tracks.folder / "work.fit").write_bytes(fit(far, detail=48))

    _, tally = match_tracks(tracks, film(photos(far, 30)))

    assert tally.not_used == {"routine_outing": 1}


def test_a_month_gets_one_at_most(tracks):
    both = [loop(18, day=3), loop(20, day=20, at_km=100)]
    for number, fixes in enumerate(both):
        keep(tracks, str(number), fixes)
    taken = [*photos(both[0], 60), *photos(both[1], 30)]

    routes, _ = match_tracks(tracks, film(taken, window=days(30)))

    assert days_of(routes) == [3]


def test_a_missed_event_still_gets_its_route_as_a_long_day(tracks):
    """Nobody described the pictures, so nothing says it was one; it was long all the same."""
    usual(tracks)
    run = out(42.4, kmh=10)
    keep(tracks, "run", run, "running")

    (day,) = match_tracks(tracks, film(photos(run, 30)))[0].days

    assert day.event is None and day.event_checked is False
    assert Special.LONG_FOR_THEM in day.special


# --- What a holiday's outings are measured against ---


def test_an_outing_shorter_than_this_persons_middle_is_not_a_highlight(tracks):
    usual(tracks, km=25, sport="cycling")
    ride = loop(21, day=2, kmh=15)

    routes, tally = trip(tracks, [ride], length=6, sport="cycling", pictures=40)

    assert routes.days == ()
    assert tally.not_used == {"ordinary_outing": 1}


def test_one_picture_in_twenty_of_the_trip_is_the_least(tracks):
    walk = loop(12, day=2)
    keep(tracks, "walk", walk)
    beach = [
        PictureFix(f"beach-{i}", out(1, day=4)[0].time.timestamp() + i, 0, None, PHONE)
        for i in range(600)
    ]

    _, tally = match_tracks(tracks, film([*photos(walk, 25), *beach], window=days(6), trip=True))

    assert tally.not_used == {"few_pictures_on_it": 1}


def test_one_of_the_longest_ever_needs_few_pictures_and_goes_first(tracks):
    usual(tracks, count=60, km=6, sport="hiking")
    longest, photographed = loop(40, day=1), loop(13, day=2, at_km=3000)
    keep(tracks, "longest", longest)
    keep(tracks, "photographed", photographed)
    taken = [*photos(longest, 12), *photos(photographed, 60)]

    routes, tally = match_tracks(tracks, film(taken, window=days(4), trip=True))

    assert days_of(routes) == [1]
    assert tally.not_used == {"others_stood_out_more": 1}


@pytest.mark.parametrize(("count", "expected"), [(6, [1]), (5, [])])
def test_one_of_the_longest_ever_is_worth_a_map_from_six_pictures(tracks, count, expected):
    usual(tracks, count=60, km=6, sport="hiking")
    longest = loop(40)
    keep(tracks, "longest", longest)

    routes, _ = match_tracks(tracks, film(photos(longest, count), window=days(4), trip=True))

    assert days_of(routes) == expected


@pytest.mark.parametrize(("length", "expected"), [(30, [1]), (365, [1, 151, 301])])
def test_a_month_has_room_for_one_outing_and_a_year_for_three_well_apart(tracks, length, expected):
    # A long run every fifth month, and a shorter one within weeks of each.
    usual(tracks, count=80, km=5)
    runs = [
        out(km, day=month + later, at_km=9 * month, kmh=10)
        for month in (1, 151, 301)
        for later, km in ((0, 21), (4, 18), (50, 19))
    ]
    for number, run in enumerate(runs):
        keep(tracks, f"long-{number}", run, "running")
    window = DateRange(datetime(2024, 6, 1), datetime(2024, 6, 1) + timedelta(days=length))
    taken = [photo for run in runs for photo in photos(run, 30)]

    routes, _ = match_tracks(tracks, film(taken, window=window))

    first = window.start.date()
    assert [(day.day - first).days + 1 for day in routes.days] == expected
