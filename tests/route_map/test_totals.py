"""The totals of a day in the film's language, without the ones in doubt."""

from __future__ import annotations

from dataclasses import replace
from datetime import date

import numpy as np
import pytest

from immich_memories.i18n import LOCALES_DIR, film_texts
from immich_memories.route_map.climbs import Climb
from immich_memories.route_map.course import Course, Plane
from immich_memories.route_map.grounds import Mark, look_of
from immich_memories.route_map.totals import (
    Ground,
    parts_of,
    rows_of,
    surface_of,
    told_of_a_trip,
    trip_totals,
)
from immich_memories.tracks.files import spans_of
from immich_memories.tracks.line import Line, Zones
from immich_memories.tracks.measuring import Source
from immich_memories.tracks.outings import family_of
from immich_memories.tracks.reading import read_track
from immich_memories.tracks.routes import RouteDay, RoutePiece, TrackPart
from immich_memories.tracks.rules import SportFamily
from tests.test_route_passages import SHARES, outing
from tests.tracks.synthetic import START, gpx, ride

DAY = replace(outing(7, SHARES), metres=146_480, climb=704, length_by=Source.DEVICE, timer=24_780)


def rows(day, locale="en", grounds=()):
    lines = [piece.line for piece in day.pieces]
    return rows_of(day, Course.of(lines, Plane.around(lines)), locale, grounds)


def totals_of(day, locale, grounds=()):
    """The figures a map stands still with, from the top."""
    return tuple(row.total for row in rows(day, locale, grounds) if row.total)


def going_of(day, share, locale="en"):
    """The figures where the point is, at this share of the way."""
    metre = share * sum(piece.line.metres for piece in day.pieces)
    return [row.going(metre) for row in rows(day, locale) if row.going]


def travelled(sport, kmh, *, hours=2.0, hill=0.0, base=200.0, climb=None, jump=False, metres=None):
    """A straight day out at these speeds, one after the other, over one hill."""
    speeds = np.repeat(np.asarray(kmh, float), int(hours * 3600 / len(kmh))) / 3.6
    along = np.concatenate(([0.0], np.cumsum(speeds)))
    if jump:
        along[len(along) // 2 :] += 400.0
    heights = base + hill * np.sin(np.linspace(0, np.pi, len(along)))
    line = Line(
        1e9 + np.arange(len(along), dtype=float),
        45 + along / 111_195,
        np.full(len(along), 6.0),
        heights,
    )
    part = TrackPart("t", 0.0, line.start, line.end)
    return RouteDay(
        date(2026, 6, 1), (RoutePiece(date(2026, 6, 1), line, part),), sport,
        metres or line.metres, climb, length_by=Source.LINE,
    )  # fmt: skip


@pytest.mark.parametrize(
    ("day", "said"),
    [
        # A race: the pace, and how long it took.
        (travelled(SportFamily.RUN, [12]), ("24 km", "5:00 min/km", "2 hrs")),
        # A quick flat ride, and a slow one with a long way down.
        (travelled(SportFamily.RIDE, [30]), ("60 km", "30 km/h on average", "30 km/h top speed")),
        (
            travelled(SportFamily.RIDE, [12, 12, 12, 66], climb=1_400),
            ("51 km", "66 km/h top speed", "+1,400 m"),
        ),
        (
            travelled(SportFamily.FOOT, [4], hours=5, hill=1_000, base=1_800, climb=1_000),
            ("20 km", "+1,000 m", "highest point 2,800 m"),
        ),
        (
            travelled(SportFamily.SKI, [10, 50], hill=900, climb=900),
            ("60 km", "−900 m", "50 km/h top speed"),
        ),
        # Hardly uphill is no climb, and a walk in the hills has a top.
        (
            travelled(SportFamily.RIDE, [25, 35], climb=200),
            ("60 km", "30 km/h on average", "35 km/h top speed"),
        ),
        (travelled(SportFamily.FOOT, [4], hill=150, climb=20), ("8 km", "highest point 350 m")),
        # Anything else, and what nobody said: what is true of all of them, and never a climb.
        (
            travelled(SportFamily.OTHER, [80], climb=500),
            ("160 km", "80 km/h on average", "80 km/h top speed"),
        ),
        (
            travelled(SportFamily.OTHER, [4], hours=5, climb=600),
            ("20 km", "4 km/h on average", "4 km/h top speed"),
        ),
    ],
)
def test_each_kind_of_travel_has_its_own_figures(day, said):
    assert totals_of(day, "en") == said


def test_there_are_never_more_than_three():
    day = travelled(SportFamily.RIDE, [15, 60], hours=4, climb=2_000)

    told = totals_of(day, "fr", [Ground("cobbles", 0.2, [])])
    assert len(told) == 3 and any("de pavés" in words for words in told)


def test_a_jump_of_the_position_is_no_top_speed():
    steady, jumped = (
        travelled(SportFamily.RIDE, [25], jump=jump, metres=50_000) for jump in (False, True)
    )

    assert totals_of(jumped, "en") == totals_of(steady, "en")


@pytest.mark.parametrize("base", [-6000, 11000])
def test_an_impossible_land_height_has_no_graph_or_highest_point(base):
    day = travelled(SportFamily.FOOT, [4], hours=5, hill=200, base=base)

    assert totals_of(day, "en") == ("20 km",)
    flat = travelled(SportFamily.FOOT, [4], hours=5)
    assert going_of(day, 0.5) == going_of(flat, 0.5)


@pytest.mark.parametrize(("base", "peak"), [(-400, "-200 m"), (8400, "8,600 m")])
def test_heights_below_sea_level_and_high_in_the_mountains_are_kept(base, peak):
    day = travelled(SportFamily.FOOT, [4], hours=5, hill=200, base=base)

    assert f"highest point {peak}" in totals_of(day, "en")
    assert peak in going_of(day, 0.5)


def recorded_run(points, **totals):
    recordings = read_track(gpx(points, sport="running", **totals))[1]
    (span,) = spans_of(recordings)
    part = TrackPart("t", 0.0, span.start, span.end)
    piece = RoutePiece(START.date(), recordings[0].line, part)
    return RouteDay(
        START.date(), (piece,), family_of(span), span.metres, span.climb, span.length_by, span.timer
    )


@pytest.mark.parametrize(("damage", "climb"), [("spike", 7950), ("step", 8000), ("none", 15000)])
def test_a_device_total_cannot_turn_a_flat_route_into_a_mountain(damage, climb):
    points = ride(hours=2, kmh=12.5)
    middle = len(points) // 2
    if damage == "spike":
        points[middle] = replace(points[middle], alt=8000)
    if damage == "step":
        points[middle:] = [replace(point, alt=8000) for point in points[middle:]]

    day = recorded_run(points, climb=climb)

    shown = totals_of(day, "en")
    assert "25 km" in shown
    assert not any(label.startswith("+") for label in shown)
    assert day.climb is None


@pytest.mark.parametrize("climb", [30_000, 15_000])
def test_a_chattering_sensor_cannot_turn_a_flat_route_into_a_mountain(climb):
    points = ride(hours=2, kmh=12.5, every=1)
    noisy = [replace(p, alt=50 + 40 * (i % 2)) for i, p in enumerate(points)]

    day = recorded_run(noisy, climb=climb)

    shown = totals_of(day, "en")
    assert "25 km" in shown
    assert not any(label.startswith("+") for label in shown)


def test_a_climb_cannot_hide_between_heights_recorded_every_second():
    points = [replace(p, alt=50) for p in ride(hours=2, kmh=12.5, every=1)]

    day = recorded_run(points, climb=2400)

    assert not any(label.startswith("+") for label in totals_of(day, "en"))
    assert day.climb is None


@pytest.mark.parametrize("base", [-410, 6300])
@pytest.mark.parametrize(("every", "noise"), [(30, 0), (1, 2)])
def test_recorded_heights_can_confirm_a_steep_climb_from_any_altitude(base, every, noise):
    points = ride(hours=1, kmh=10, every=every)
    uphill = [
        replace(point, alt=base + 2000 * i / (len(points) - 1) + noise * (i % 2))
        for i, point in enumerate(points)
    ]

    assert "+2,000 m" in totals_of(recorded_run(uphill, climb=2000), "en")


def test_a_device_can_report_the_climb_without_exporting_its_heights():
    points = [replace(point, alt=np.nan) for point in ride(hours=1, kmh=10)]

    assert "+640 m" in totals_of(recorded_run(points, climb=640), "en")


def test_sorting_a_broken_clock_does_not_restore_the_pace():
    points = ride(start=START.replace(hour=23), hours=2, kmh=12, every=5)
    points = [replace(point, alt=50) for point in points]
    assert totals_of(recorded_run(points), "en") == ("24 km", "5:00 min/km", "2 hrs")

    points[100], points[101] = points[101], points[100]
    damaged = recorded_run(points)
    assert not any("min/km" in word or "hrs" in word for word in totals_of(damaged, "en"))
    assert not any("min/km" in word for word in going_of(damaged, 0.5))
    assert _parts(damaged) == []


def test_a_bad_timer_cannot_turn_a_run_into_a_speed_record():
    points = [replace(point, alt=50) for point in ride(hours=1, kmh=12, every=5)]
    day = recorded_run(points, metres=12_000, seconds=1)

    assert totals_of(day, "en") == ("12.0 km", "5:00 min/km", "1 hr")


def test_without_heights_nothing_is_said_of_them():
    day = travelled(SportFamily.FOOT, [4], hours=5, hill=1_000)
    line = day.pieces[0].line
    flat = replace(line, altitudes=np.full(len(line), np.nan))

    assert totals_of(replace(day, pieces=(replace(day.pieces[0], line=flat),)), "en") == ("20 km",)


def test_what_goes_with_the_point_is_the_distance_and_what_changes():
    ride = travelled(SportFamily.RIDE, [20, 40])
    assert going_of(ride, 0.2) == ["11 km", "20 km/h"]
    assert going_of(ride, 0.9) == ["53 km", "40 km/h"]

    # The same all the way is nothing to follow.
    assert going_of(travelled(SportFamily.RIDE, [30]), 0.76) == ["45 km"]

    # On foot a speed is a pace, and the hill says more than it.
    hike = travelled(SportFamily.FOOT, [3, 6], hours=5, hill=2_000, base=800)
    assert going_of(hike, 0.75) == ["16 km", "1,910 m", "10:00 min/km"]


def test_a_graph_is_high_where_it_was_fast_and_where_it_was_high():
    for sport in (SportFamily.RUN, SportFamily.RIDE, SportFamily.OTHER):
        graph = rows(travelled(sport, [8, 16]))[1].graph
        assert graph.shares[20] < 0.05 and graph.shares[-20] > 0.95

    hill = rows(travelled(SportFamily.FOOT, [4], hours=5, hill=1_500))[1].graph
    assert hill.shares[0] < 0.05 and hill.shares[80] > 0.95


def test_heights_that_are_missing_or_only_noise_have_no_graph():
    day = travelled(SportFamily.FOOT, [3, 6], hours=5, hill=1_000)
    [piece] = day.pieces
    shaking = np.random.default_rng(5).normal(0, 9, len(piece.line))
    for heights in (np.full(len(piece.line), np.nan), shaking):
        bad = replace(day, pieces=(replace(piece, line=replace(piece.line, altitudes=heights)),))
        assert going_of(bad, 0.75) == ["16 km", "10:00 min/km"]


def _with_power(day, *watts):
    """The same day with these watts, one after the other."""
    [piece] = day.pieces
    at = np.arange(len(piece.line)) * len(watts) // len(piece.line)
    line = replace(piece.line, powers=np.asarray(watts, float)[at])
    return replace(day, pieces=(replace(piece, line=line),))


def test_power_is_told_beside_what_else_changes():
    quick = _with_power(travelled(SportFamily.RIDE, [30, 40]), 150, 350)
    assert totals_of(quick, "en") == ("70 km", "250 W on average", "35 km/h on average")
    assert going_of(quick, 0.25) == ["17 km", "150 W", "30 km/h"]

    # The hill leaves room for speed and power.
    hilly = travelled(SportFamily.RIDE, [30, 40], hill=3_000, base=0, climb=3_000)
    assert len([row for row in rows(_with_power(hilly, 150, 350)) if row.graph]) == 2


def test_rolling_is_no_power_and_a_silent_sensor_says_nothing():
    day = travelled(SportFamily.RIDE, [30])
    rolled = rows(_with_power(day, 200, 0))[1]
    assert (rolled.going(55_000), rolled.total) == ("0 W", "100 W on average")

    for watts in ((200, np.nan), (np.nan,), (0,)):
        assert "W" not in " ".join(totals_of(_with_power(day, *watts), "en"))


def test_a_stop_is_no_dip_in_the_graph():
    day = travelled(SportFamily.RIDE, [15, 30])
    [piece] = day.pieces
    line = piece.line
    times = line.times + 1_800 * (np.arange(len(line)) > len(line) * 0.3)
    stopped = replace(day, pieces=(replace(piece, line=replace(line, times=times)),))

    one, other = (rows(each)[1].graph.shares for each in (day, stopped))
    assert np.abs(one - other).max() < 0.05


def test_a_trip_is_told_by_its_length_and_its_days():
    assert trip_totals(163_400, 4, None, "fr") == ("163 km", "4 jours")
    assert trip_totals(163_400, 1, None, "fr") == ("163 km",)
    assert trip_totals(163_400, 4, 2_346.0, "en") == ("163 km", "4 days", "+2,350 m")
    # On the flat it says nothing.
    assert trip_totals(163_400, 4, 3.0, "en") == ("163 km", "4 days")
    assert told_of_a_trip(163_400, "en")(0.5) == "82 km"


def test_the_words_of_a_figure_are_there_in_every_language():
    for folder in LOCALES_DIR.iterdir():
        if (folder / "LC_MESSAGES" / "messages.po").is_file():
            words = film_texts(folder.name)
            assert all("{speed}" in words[f"figure.{key}_speed"][0] for key in ("average", "top"))
            assert "{height}" in words["figure.highest"][0]


@pytest.mark.parametrize(
    ("locale", "said"),
    [
        ("fr", ("146,5 km", "21 km/h de moyenne")),
        ("en", ("146.5 km", "21 km/h on average")),
    ],
)
def test_the_day_is_told_in_the_language_of_the_film(locale, said):
    lead, *others = totals_of(DAY, locale)
    assert (lead, said[1] in others) == (said[0], True)


def test_a_length_read_from_positions_is_told_in_whole_kilometres():
    assert totals_of(replace(DAY, length_by=Source.LINE), "fr")[0] == "146 km"


def test_what_is_in_doubt_is_not_told():
    told = " ".join(totals_of(replace(DAY, length_by=Source.DOUBTFUL), "fr"))

    # Neither the length nor a speed made of it.
    assert "146" not in told
    assert "moyenne" not in told
    # A climb that rounds to none says nothing either.
    for climb in (None, 0, 4):
        assert "+" not in " ".join(totals_of(replace(DAY, climb=climb), "fr"))


@pytest.mark.parametrize(
    ("day", "said"),
    [
        (travelled(SportFamily.OTHER, [80]), ()),
        (travelled(SportFamily.RUN, [12]), ()),
        (travelled(SportFamily.RIDE, [12, 66], climb=1_400), ("+1,400 m",)),
        (travelled(SportFamily.SKI, [10, 50], hill=900, climb=900), ("−900 m",)),
    ],
)
def test_without_a_length_to_trust_no_speed_is_told_but_what_the_heights_say_is(day, said):
    """The speeds and the length come from the same positions."""
    doubtful = replace(day, length_by=Source.DOUBTFUL)

    assert totals_of(doubtful, "en") == said
    assert not any("km" in figure for figure in going_of(doubtful, 0.5))


@pytest.mark.parametrize(
    ("locale", "said"),
    [("fr", "29 km de pavés"), ("en", "29 km of cobbles"), ("ja", "石畳 29 km")],
)
def test_a_surface_is_told_whatever_else_there_is(locale, said):
    length = Course.of([DAY.pieces[0].line], Plane.around([DAY.pieces[0].line])).length
    stones = Ground("cobbles", 0.2, [Mark(0.3 * length, 0.5 * length, look_of("cobbles"))])

    assert surface_of(DAY, "cobbles", 0.2, locale) == said
    assert totals_of(DAY, locale, [stones])[1] == said
    # As the point goes it is what has been, and nothing before the first of it.
    [row] = [row for row in rows(DAY, locale, [stones]) if row.ground]
    assert row.going(0.2 * length) == ""
    assert row.going(0.6 * length) == said != row.going(0.4 * length)
    assert len(rows(DAY, locale, [stones, stones._replace(word="gravel"), stones])) == 3


def _parts(day, locale="en"):
    lines = [piece.line for piece in day.pieces]
    return [words for _, words in parts_of(day, Course.of(lines, Plane.around(lines)), locale, 2)]


def test_a_climb_and_a_descent_are_told_with_their_length_and_how_steep_they_are():
    over = travelled(SportFamily.FOOT, [4], hours=3, hill=800, base=400)

    up, down = _parts(over)
    assert up.startswith("Climb · ") and "% · " in up and up.endswith("mins")
    assert down.startswith("Descent · ") and " km · " in down
    # A lift is no climb, and a length in doubt says nothing.
    assert [words.split()[0] for words in _parts(replace(over, sport=SportFamily.SKI))] == [
        "Descent"
    ]
    assert _parts(replace(over, length_by=Source.DOUBTFUL)) == []


@pytest.mark.parametrize(("rise", "steep"), [(1800, ""), (180, "18% · ")])
def test_an_impossible_slope_loses_only_the_percentage(rise, steep):
    day = travelled(SportFamily.FOOT, [4])
    lines = [piece.line for piece in day.pieces]
    course = Course.of(lines, Plane.around(lines))
    climb = Climb("Pebble", 0, 1000, rise)

    [(_, label)] = parts_of(day, course, "en", 1, [climb])

    assert label == f"Pebble · 1.0 km · {steep}15 mins"


def test_the_fastest_part_is_told_and_an_even_way_has_none():
    [fastest] = _parts(travelled(SportFamily.RIDE, [20, 20, 40, 20]))
    assert fastest.startswith("Fastest part · ") and "km/h" in fastest
    [pace] = _parts(travelled(SportFamily.RUN, [8, 8, 14, 8]), "fr")
    assert pace.startswith("Partie la plus rapide · ") and pace.endswith("min/km")
    assert _parts(travelled(SportFamily.RIDE, [25, 25])) == []


def test_every_language_has_a_word_for_each_part():
    for folder in LOCALES_DIR.iterdir():
        if (folder / "LC_MESSAGES" / "messages.po").is_file():
            words = film_texts(folder.name)
            keys = ("climb", "descent", "speed", "power")
            assert len({words[f"part.{key}"][0] for key in keys}) == 4, folder.name


def test_no_surface_is_told_without_a_word_or_a_length():
    assert surface_of(DAY, "chocolate", 0.2, "fr") is None
    doubtful = replace(DAY, length_by=Source.DOUBTFUL)
    assert surface_of(doubtful, "cobbles", 0.2, "fr") is None


def test_every_run_has_its_pace_and_its_height_under_it():
    """What changes little comes second, but it is there."""
    even = travelled(SportFamily.RUN, [12, 12.9], hill=30)

    graphs = [row.graph.what.value for row in rows(even) if row.graph]

    assert sorted(graphs) == ["height", "speed"]
    # Shades would show what isn't there.
    assert all(row.graph.buckets is None for row in rows(even) if row.graph)


def test_heights_the_climb_is_in_doubt_of_still_have_a_graph_and_a_jump_has_none():
    day = travelled(SportFamily.FOOT, [4], hours=5, hill=900)
    [piece] = day.pieces
    shaky = piece.line.altitudes + np.random.default_rng(5).normal(0, 15, len(piece.line))
    jumping = np.where(np.arange(len(piece.line)) < 200, 200.0, 1_200.0)

    def graphs(heights):
        line = replace(piece.line, altitudes=heights)
        return [r for r in rows(replace(day, pieces=(replace(piece, line=line),))) if r.graph]

    assert len(graphs(shaky)) == 1
    assert graphs(jumping) == []


def test_a_part_the_device_did_not_count_is_in_no_figure():
    day = travelled(SportFamily.RIDE, [30], metres=40_000)
    [piece] = day.pieces
    share = piece.line.along() / piece.line.metres
    # A lift from the first third to the second.
    line = piece.line.part((share < 1 / 3) | (share > 2 / 3))
    lifted = replace(day, pieces=(replace(piece, line=line),))

    assert going_of(lifted, 0.3)[0] == "18 km"
    assert going_of(lifted, 0.6)[0] == "20 km"
    assert going_of(lifted, 0.86)[0] == "31 km"


def _bars(day, seed=0):
    lines = [piece.line for piece in day.pieces]
    told = rows_of(day, Course.of(lines, Plane.around(lines)), "en", (), seed)
    return next((r for r in told if r.graph and r.graph.what.value == "speed"), None)


@pytest.mark.parametrize(
    ("kmh", "hours", "bars"),
    [([12, 11], 1, 12), ([30, 28], 2, 12), ([25], 0.2, 0), ([30, 27], 8, 23)],
    ids=["a kilometre each", "five each", "too few", "ten each"],
)
def test_a_steady_way_is_told_in_parts_of_a_round_length(kmh, hours, bars):
    row = _bars(travelled(SportFamily.RIDE, kmh, hours=hours))

    assert (len(row.graph.bars) if row else 0) == pytest.approx(bars, abs=1 if bars > 12 else 0)


def test_one_that_goes_up_and_down_a_lot_is_a_curve():
    assert not _bars(travelled(SportFamily.RUN, [8, 16] * 20)).graph.bars
    # Where the parts show it just as well they stay.
    assert _bars(travelled(SportFamily.RUN, [8, 16])).graph.bars


def test_the_fastest_part_alone_is_the_darkest_and_the_way_has_its_shades():
    row = _bars(travelled(SportFamily.RUN, [10, 10.5, 11, 13, 12, 11.5]))
    steps = [split.step for split, _ in row.graph.bars]
    best = max(row.graph.bars, key=lambda bar: bar[0].mean)[0]

    assert steps.count(3) == 1 and best.step == 3
    assert row.graph.buckets.at(np.array([(best.since + best.until) / 2])) == [3]
    # The number under way is the one of its bar.
    assert row.going(best.since + 1) == row.going(best.until - 1)


def test_a_close_call_is_settled_by_the_seed_and_stays():
    day = travelled(SportFamily.RUN, [10, 15] * 10)
    told = [bool(_bars(day, seed).graph.bars) for seed in range(12)]

    assert set(told) == {True, False}
    assert told == [bool(_bars(day, seed).graph.bars) for seed in range(12)]


def _with_heart(day, *beats):
    [piece] = day.pieces
    at = np.arange(len(piece.line)) * len(beats) // len(piece.line)
    line = replace(piece.line, hearts=np.asarray(beats, float)[at])
    return replace(day, pieces=(replace(piece, line=line),))


def test_the_heart_takes_the_place_of_missing_power():
    even = _with_heart(travelled(SportFamily.RIDE, [30]), 120, 150, 170)
    assert totals_of(even, "en")[:2] == ("60 km", "147 bpm on average")
    assert going_of(even, 0.9)[1] == "170 bpm"

    hilly = _with_heart(travelled(SportFamily.RIDE, [15, 30], hill=1_500, climb=1_500), 140, 150)
    assert totals_of(hilly, "en") == ("45 km", "22 km/h on average", "145 bpm on average")


def test_a_run_never_goes_without_its_pace():
    run = travelled(SportFamily.RUN, [11.6, 12.4], hill=900, climb=900)
    told = totals_of(_with_heart(_with_power(run, 150, 300), 120, 175), "en")

    assert told == ("24 km", "225 W on average", "5:00 min/km")


def test_two_graphs_of_the_same_shape_say_one_thing():
    """The harder somebody works, the faster the heart: then the height says more."""
    ride = travelled(SportFamily.RIDE, [30], hill=120)
    day = _with_heart(_with_power(ride, 100, 300, 100, 300), 120, 175, 120, 175)

    graphs = [row.graph.what.value for row in rows(day) if row.graph]

    assert graphs == ["power", "height"]


@pytest.mark.parametrize(("beats", "zoned"), [((140, 150, 145), True), ((100, 175, 120), False)])
def test_zones_take_the_place_of_a_curve_that_says_little(beats, zoned):
    day = _with_heart(travelled(SportFamily.RIDE, [30]), *beats)
    [piece] = day.pieces
    line = replace(piece.line, zones=Zones("hearts", (30.0, 60.0, 10.0)))
    day = replace(day, pieces=(replace(piece, line=line),))

    heart = next(row.graph for row in rows(day) if row.graph and row.graph.what.value == "heart")

    assert list(heart.zones) == ([0.3, 0.6, 0.1] if zoned else [])


def test_the_live_figures_on_a_short_climb_do_not_average_in_the_fast_approach():
    # A short climb in a long stage, with much faster riding on either side.
    day = travelled(
        SportFamily.RIDE, [36, 44, 44, 36, 40] * 5 + [20] + [36, 44, 44, 36, 40] * 5, hours=5.1
    )
    [piece] = day.pieces
    line = piece.line
    along = line.along()
    inside = np.abs(along - line.metres / 2) < 1000
    line = replace(line, powers=np.where(inside, 400.0, 150.0 + 50 * np.sin(along / 3000)))
    day = replace(day, pieces=(replace(piece, line=line),))
    course = Course.of([line], Plane.around([line]))
    shown = [
        r.going(course.length / 2) for r in rows_of(day, course, "en", continuous=True) if r.going
    ]
    assert "20 km/h" in shown and "400 W" in shown
