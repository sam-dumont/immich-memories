"""What the recordings are to a film: the journey itself, a few outings, one day, or nothing."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta

import pytest

from immich_memories.timeperiod import DateRange
from immich_memories.tracks.clocks import PictureFix
from immich_memories.tracks.library import TrackLibrary
from immich_memories.tracks.matching import match_tracks
from immich_memories.tracks.outings import Special
from immich_memories.tracks.routes import Role
from tests.tracks.outings import days, film, keep, loop, out, photos
from tests.tracks.synthetic import Fix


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
    walks = [loop(8 + 2 * d, day=d) for d in range(1, 8)]

    routes, tally = trip(tracks, walks, length=7)

    assert routes.role is Role.HIGHLIGHTS
    assert tally.not_used["routine_outing"] > 0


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
    assert Special.LONGEST in routes.days[1].special
    assert tally.not_used == {"others_stood_out_more": 1, "ordinary_outing": 1}


def test_there_is_one_map_a_day_and_three_at_most(tracks):
    walks = [loop(8, day=day, at_km=30 * day) for day in range(1, 15)]
    second = loop(8, day=1, hour=5, at_km=30)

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


def test_a_long_ride_done_every_week_is_a_routine(tracks):
    for week in range(1, 8):
        keep(tracks, f"week-{week}", loop(90, day=1 - 7 * week, kmh=25), "cycling")
    keep(tracks, "today", loop(90, kmh=25), "cycling")

    _, tally = match_tracks(tracks, film(photos(loop(90, kmh=25), 30)))

    assert tally.not_used == {"routine_outing": 1}


def test_a_missed_event_still_gets_its_route_as_a_long_day(tracks):
    """Nobody described the pictures, so nothing says it was one; it was long all the same."""
    usual(tracks)
    run = out(42.4, kmh=10)
    keep(tracks, "run", run, "running")

    (day,) = match_tracks(tracks, film(photos(run, 30)))[0].days

    assert day.event is None and day.event_checked is False
    assert Special.LONG_FOR_THEM in day.special


# --- What an outing is measured against ---


def elsewhere(*on: int, count: int = 30) -> list[PictureFix]:
    """Pictures of these days that no recording has anything to do with, from morning to evening."""
    return [
        picture
        for day in on
        for picture in photos(out(1, day=day, kmh=0.1), count, name=f"at-home-{day}", placed=False)
    ]


# As slow as a wheelchair and as fast as a train: the same rules have to do for all of them.
EVERY_WAY = [
    ("wheelchair_push_walk", 4, 1.5),
    ("Handcycle", 40, 18),
    ("motorcycling", 180, 60),
    ("sailing", 25, 8),
    ("resort_skiing_snowboarding", 35, 12),
    ("driving", 300, 90),
    ("", 30, 14),
    ("zzgrub", 30, 14),
]


@pytest.mark.parametrize(("sport", "km", "kmh"), EVERY_WAY)
def test_what_stood_out_has_a_map_however_somebody_moved(tracks, sport, km, kmh):
    outing = loop(km, day=9, kmh=kmh)
    keep(tracks, "the-one", outing, sport)
    taken = [*photos(outing, 40), *elsewhere(2, 5, 14, 20, 28, count=8)]

    routes, tally = match_tracks(tracks, film(taken, window=days(30)))

    assert (days_of(routes), tally.used) == ([9], 1)


@pytest.mark.parametrize(("sport", "km", "kmh"), EVERY_WAY)
def test_a_film_of_that_day_has_its_main_outing(tracks, sport, km, kmh):
    """Whatever it was, short or done every week: it is what the film is about."""
    outing = loop(km, kmh=kmh)
    keep(tracks, "the-one", outing, sport)
    for week in range(1, 5):
        keep(tracks, f"week-{week}", loop(km, day=1 - 7 * week, kmh=kmh), sport)

    about = replace(film([*photos(outing, 5), *elsewhere(1)]), is_one_event=True)

    assert days_of(match_tracks(tracks, about)[0]) == [1]


@pytest.mark.parametrize(("sport", "km", "kmh"), EVERY_WAY)
def test_the_same_way_every_week_has_none(tracks, sport, km, kmh):
    taken = []
    for number, day in enumerate((3, 10, 17, 24)):
        again = loop(km, day=day, kmh=kmh)
        keep(tracks, str(number), again, sport)
        taken += photos(again, 10)

    routes, tally = match_tracks(tracks, film(taken, window=days(28)))

    assert (routes.role, routes.days) == (Role.NONE, ())
    assert tally.not_used == {"routine_outing": 4}


def test_a_stroll_to_the_playground_is_not_the_day(tracks):
    stroll = loop(2, day=2, kmh=2)
    keep(tracks, "stroll", stroll)
    taken = [*photos(stroll, 70), *elsewhere(1, 2, 3, 4, 5)]

    routes, tally = match_tracks(tracks, film(taken, window=days(5), trip=True))

    assert routes.days == ()
    assert tally.not_used == {"few_pictures_on_it": 1}


def test_a_long_walk_nobody_photographed_needs_no_map(tracks):
    walk = loop(20, day=2)
    keep(tracks, "walk", walk)
    taken = [*photos(walk, 3), *elsewhere(1, 2, 3, 4, 5)]

    _, tally = match_tracks(tracks, film(taken, window=days(5), trip=True))

    assert tally.not_used == {"few_pictures_on_it": 1}


def test_a_great_outing_with_few_pictures_goes_before_an_ordinary_day(tracks):
    usual(tracks, count=40, km=6, sport="hiking")
    # Half of that day's hours, and fewer pictures than most days have.
    great, ordinary = loop(45, day=3, kmh=8, hour=1), loop(8, day=5, kmh=8, at_km=900)
    keep(tracks, "great", great)
    keep(tracks, "ordinary", ordinary)
    taken = [*photos(great, 12), *photos(ordinary, 14), *elsewhere(5, count=14)]
    taken += elsewhere(1, 9, 14, 20, 28, count=20)

    routes, _ = match_tracks(tracks, film(taken, window=days(28)))

    assert days_of(routes) == [3]


@pytest.mark.parametrize("length", [6, 30, 300])
def test_each_part_of_a_film_has_its_best_outing_at_most(tracks, length):
    """Two in each third, however long the film is."""
    days_in = [round(length * part / 6) + 1 for part in range(6)]
    window = DateRange(datetime(2024, 6, 1), datetime(2024, 6, 1) + timedelta(days=length))
    taken = []
    for number, day in enumerate(days_in):
        walk = loop(12 + number, day=day, at_km=100 * number)
        keep(tracks, str(number), walk)
        taken += photos(walk, 20 + 10 * (number % 2))

    routes, tally = match_tracks(tracks, film(taken, window=window))

    first = window.start.date()
    assert [(day.day - first).days + 1 for day in routes.days] == days_in[1::2]
    assert (tally.used, sum(tally.not_used.values())) == (3, 3)
