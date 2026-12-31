"""The totals of a day in the film's language, without the ones in doubt."""

from __future__ import annotations

from dataclasses import replace
from datetime import date

import numpy as np
import pytest

from immich_memories.i18n import LOCALES_DIR, film_texts
from immich_memories.route_map.course import Course, Plane
from immich_memories.route_map.totals import (
    surface_of,
    told_of_a_trip,
    told_on_the_way,
    totals_of,
    trip_totals,
)
from immich_memories.tracks.line import Line
from immich_memories.tracks.measuring import Source
from immich_memories.tracks.routes import RouteDay, RoutePiece, TrackPart
from immich_memories.tracks.rules import SportFamily
from tests.test_route_passages import SHARES, outing

DAY = replace(outing(7, SHARES), metres=146_480, climb=704, length_by=Source.DEVICE, timer=24_780)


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
            ("51 km", "+1,400 m", "66 km/h top speed"),
        ),
        (
            travelled(SportFamily.FOOT, [4], hours=5, hill=1_000, base=1_800, climb=1_000),
            ("20 km", "+1,000 m", "highest point 2,800 m"),
        ),
        (
            travelled(SportFamily.SKI, [10, 50], hill=900, climb=900),
            ("60 km", "−900 m", "50 km/h top speed"),
        ),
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

    _, first, _ = totals_of(day, "fr", "29 km de pavés")
    assert first == "29 km de pavés"


def test_a_jump_of_the_position_is_no_top_speed():
    steady, jumped = (
        travelled(SportFamily.RIDE, [25], jump=jump, metres=50_000) for jump in (False, True)
    )

    assert totals_of(jumped, "en") == totals_of(steady, "en")


def test_without_heights_nothing_is_said_of_them():
    day = travelled(SportFamily.FOOT, [4], hours=5, hill=1_000)
    line = day.pieces[0].line
    flat = replace(line, altitudes=np.full(len(line), np.nan))

    assert totals_of(replace(day, pieces=(replace(day.pieces[0], line=flat),)), "en") == ("20 km",)


def going_of(day, locale="en"):
    lines = [piece.line for piece in day.pieces]
    course = Course.of(lines, Plane.around(lines))
    return course, told_on_the_way(day, course, locale)


def test_what_goes_with_the_point_suits_the_travel():
    course, told = going_of(travelled(SportFamily.RIDE, [20, 40]))
    assert (told(2_000, 4_000), told(50_000, 52_000)) == ("20 km/h", "40 km/h")

    _, told = going_of(travelled(SportFamily.RUN, [12]))
    assert told(2_000, 4_000) == "5:00 min/km"

    course, told = going_of(
        travelled(SportFamily.FOOT, [4], hours=5, hill=1_000, base=1_800, climb=1_000)
    )
    assert told(course.length / 2 - 100, course.length / 2) == "2,800 m"

    _, told = going_of(travelled(SportFamily.OTHER, [80]))
    assert told(9_000, 12_000) == "12 km"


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
    assert going_of(doubtful)[1] is None


@pytest.mark.parametrize(
    ("locale", "said"),
    [("fr", "29 km de pavés"), ("en", "29 km of cobbles"), ("ja", "石畳 29 km")],
)
def test_a_surface_is_told_before_the_climb(locale, said):
    surface = surface_of(DAY, "cobbles", 0.2, locale)

    assert surface == said
    assert totals_of(DAY, locale, surface)[1].startswith(said)


def test_no_surface_is_told_without_a_word_or_a_length():
    assert surface_of(DAY, "chocolate", 0.2, "fr") is None
    doubtful = replace(DAY, length_by=Source.DOUBTFUL)
    assert surface_of(doubtful, "cobbles", 0.2, "fr") is None
