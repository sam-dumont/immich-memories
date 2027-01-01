"""Cross-check a name using local signs and the recording, without a model or the web."""

from dataclasses import replace
from datetime import datetime, timedelta

import pytest

from immich_memories.analysis.events.recognise import Group, recognise
from immich_memories.analysis.events.signs import SignPicture
from immich_memories.db import StoreLocation, open_store
from immich_memories.tracks.events import EventShot

DAY = datetime(2031, 6, 8, 9)
POINT = (28.0, 66.0)


def group(*signs, sport="", metres=0.0, year=2031, town="Oakford", point=POINT):
    start = DAY.replace(year=year)
    pics = tuple(
        SignPicture(
            f"{year}-{i}",
            start + timedelta(minutes=i),
            tuple(s.split("|")),
            shows=EventShot.COURSE,
            captioned=True,
        )
        for i, s in enumerate(signs)
    )
    return Group(
        tuple(p.asset_id for p in pics),
        (start, pics[-1].taken),
        pics,
        (town,),
        place=point,
        sport=sport,
        metres=metres,
        endpoints=(town,) if sport else (),
    )


@pytest.fixture
def store(tmp_path):
    return open_store(location=StoreLocation(url=f"sqlite:///{tmp_path / 'film.db'}"))


def name(store, g):
    return recognise(store, g, None, None).shown


@pytest.mark.parametrize(
    "word,town", [("Marathon", "Oakford"), ("Maratón", "Valdeoro"), ("Maratona", "Ponteverde")]
)
def test_the_watch_settles_a_distance_and_the_town_is_on_another_sign(store, word, town):
    g = group(word + "2031", word, town + "|08.06.203", sport="running", metres=42450, town=town)
    assert name(store, g) == f"{town} {word}"


@pytest.mark.parametrize(
    "sport,metres", [("cycling", 42500), ("running", 21020), ("running", 10000)]
)
def test_a_banner_cannot_promote_a_run_to_a_longer_one(store, sport, metres):
    assert name(store, group("Marathon", "Marathon", "Oakford", sport=sport, metres=metres)) is None


def test_the_banner_names_a_festival_even_with_an_old_year_on_the_shirt(store):
    g = group("STARFIELD|Jazz Festival|2028", "STARFIELD", "STARFIELD")
    assert name(store, g) == "Starfield Jazz Festival"


@pytest.mark.parametrize("line", ["SILVER BANK", "THE GREEN BAND", "Oakford Classic 21"])
def test_sponsors_bands_and_single_event_signs_do_not_name_an_outing(store, line):
    assert name(store, group(line, "SILVER BANK", "THE GREEN BAND")) is None


def test_local_event_name_can_span_signs_and_editions(store):
    a = group(
        "RIDGE|OAKF0RD|CHALLENGE",
        "RIDGE|OAKFURD|CHALLENGE",
        "RIDGE OAKFORD",
        sport="cycling",
        metres=66000,
    )
    assert name(store, a) == "Ridge-Oakford Challenge"
    b = group("RIDGE OAKFORD", "RIDGE|OAKFORD", sport="cycling", year=2032, metres=149000)
    assert name(store, b) == "Ridge-Oakford Challenge"


def test_another_sport_another_start_or_a_lone_sign_is_not_a_repeat(store):
    a = group(
        "RIDGE|OAKFORD|CHALLENGE",
        "RIDGE|OAKFORD|CHALLENGE",
        "RIDGE OAKFORD",
        sport="cycling",
        metres=66000,
    )
    assert name(store, a)
    b = group("RIDGE OAKFORD", "RIDGE|OAKFORD", sport="cycling", year=2032, metres=149000)
    assert name(store, replace(b, sport="running")) is None
    assert name(store, replace(b, place=(28.09, 66.0))) is None
    assert name(store, replace(b, signs=b.signs[:1])) is None


def test_independent_readings_outvote_a_repeated_ocr_error(store):
    g = group("STARFIELD|STAREIELD|Jazz Festival", "STARFIELD", "STARFIELD", "STAREIELD")
    assert name(store, g) == "Starfield Jazz Festival"


def test_competing_festival_names_tie(store):
    g = group("STARFIELD|Jazz Festival", "STARFIELD", "OAKWOOD|Jazz Festival", "OAKWOOD")
    assert name(store, g) is None


def test_the_recorded_ends_lead_the_search_and_the_title():
    from types import SimpleNamespace

    from immich_memories.analysis.events.film import _Home, _outing
    from immich_memories.analysis.events.recording import Recording
    from immich_memories.titles.film_title import _outing_place
    from tests.test_event_endpoints import _route

    photos = _route("Nearby", "Nearby")
    rec = Recording(
        "cycling",
        DAY,
        50000,
        frozenset(),
        None,
        (("Lakeford", (20.0, 30.0)), ("Oakford", (20.0, 31.0))),
    )
    outing = _outing(photos, _Home(0, 0, "Home"), rec)
    assert outing and outing.endpoints == ("Lakeford", "Oakford")
    assert _outing_place([SimpleNamespace(asset=a) for a in photos], rec) == "Oakford"


def test_public_heading_can_complete_an_amateur_ride_but_not_rename_it_as_the_pro_race():
    from immich_memories.analysis.events.finder import Outing, find_event
    from immich_memories.analysis.events.search import Result

    class Site:
        def search(self, query, region):
            assert "Ridge" not in query
            return [
                Result("Ridge-Oakford", "https://ride.example/pro", ""),
                Result("Ride the Ridge-Oakford Challenge 2031", "https://ride.example/public", ""),
            ]

    outing = Outing(
        DAY, ("Oakford",), "gb", ("en",), sport="cycling", course_pairs=(("ridge", "oakford"),)
    )
    found = find_event(
        outing,
        search=Site(),
        ask=None,
        read=lambda u: (
            "Ridge-Oakford Challenge, 8 June 2031, Oakford"
            if u.endswith("public")
            else "Ridge-Oakford, 8 June 2031, Oakford"
        ),
    )
    assert found.name == "Ridge-Oakford Challenge"
    assert found.page == "https://ride.example/public"


@pytest.mark.parametrize(
    "phrase,expected",
    [
        ("SKYLINE TRAIL", "Skyline Trail"),
        ("LUNE TOUR|FINISH", "Lune Tour"),
        ("ABC CRIT", "ABC Crit"),
        ("10 KM VALDEORO", "10 km Valdeoro"),
    ],
)
def test_independent_undated_readings_without_captions(store, phrase, expected):
    outing = group(phrase, phrase, sport="running", metres=9800)
    signs = tuple(replace(p, captioned=False, shows=None) for p in outing.signs)
    assert name(store, replace(outing, signs=signs)) == expected


def test_the_same_name_spans_multiple_lines_or_a_single_route_sign(store):
    assert (
        name(
            store,
            group(
                "Valdeoro|Nocturna|Media Maratón", sport="running", metres=21100, town="Valdeoro"
            ),
        )
        == "Valdeoro Nocturna Media Maratón"
    )
    assert (
        name(
            store, group("HALF|MARATHON", "HALF MARATHON", "Oakford", sport="running", metres=21100)
        )
        == "Oakford Half Marathon"
    )


def test_same_sport_place_week_and_similar_length_can_fill_in_another_year(store):
    known = group("DUNE TOUR", "DUNE TOUR|START", sport="cycling", metres=50000)
    assert name(store, known) == "Dune Tour"
    later = group("START", sport="cycling", year=2032, metres=49000)
    assert name(store, later) == "Dune Tour"
    assert name(store, replace(later, metres=23000)) is None


def test_a_repeated_sport_slogan_is_distinct_from_a_sponsor_and_circuit(store):
    g = group(*(["ROWING FOR PEACE"] * 3), sport="rowing")
    assert name(store, g) == "Rowing for Peace"
    g = group("MOON|ACME WORLD TOUR", "MOON|ACME WORLD TOUR", sport="cycling")
    assert name(store, g) is None


def test_a_bib_line_does_not_replace_the_recorded_town(store):
    g = group("104|Elmer|Marathon", "226|Elmer|Marathon", "Oakford", sport="running", metres=42450)
    assert name(store, g) == "Oakford Marathon"


def test_a_damaged_place_needs_a_second_picture_before_correcting_it(store):
    g = group("10 KM OAKFURD", sport="running", metres=9900)
    assert name(store, g) is None


def test_an_earlier_unnamed_film_can_learn_from_a_later_edition(store):
    from types import SimpleNamespace

    from immich_memories.analysis.events.film import event_of_film
    from immich_memories.config.loader import Config
    from tests.store.test_event_names import immich_with, picture

    earlier = group("START", "FINISH", sport="rowing", metres=17200)
    assert name(store, earlier) is None
    known = group("LAGO REGATTA", "LAGO REGATTA", sport="rowing", metres=17000, year=2032)
    assert name(store, known) == "Lago Regatta"
    clips = [
        SimpleNamespace(asset=picture(p.asset_id, i * 10, start=DAY, at=POINT))
        for i, p in enumerate(earlier.signs)
    ]
    client = immich_with()
    assert (
        event_of_film(clips, [], config=Config(), client=client, store=store)
        == "Lago Regatta · 2031"
    )
    client.get_asset_ocr_text.assert_not_called()


def test_a_single_sports_club_sign_does_not_name_an_event(store):
    assert name(store, group("OAKFORD ROWING CLUB", sport="rowing")) is None


@pytest.mark.parametrize(
    "half,full",
    [
        ("Half Marathon", "Full Marathon"),
        ("Semi-marathon", "Marathon Complet"),
        ("Halve Marathon", "Hele Marathon"),
        ("Halbmarathon", "Vollmarathon"),
        ("Media Maratón", "Maratón Completo"),
        ("Mezza Maratona", "Maratona Completa"),
        ("Meia Maratona", "Maratona Inteira"),
        ("Półmaraton", "Pełny Maraton"),
        ("Půlmaraton", "Celý Maraton"),
        ("Halvmaraton", "Helmaraton"),
        ("Полумарафон", "Полный Марафон"),
        ("ハーフマラソン", "フルマラソン"),
        ("半程马拉松", "全程马拉松"),
        ("하프 마라톤", "풀 마라톤"),
    ],
)
def test_a_distance_alone_needs_its_recorded_town_on_a_sign(store, half, full):
    for label, metres in [(half, 21100), (full, 42200)]:
        seen = group(label, label, sport="running", metres=metres)
        assert name(store, seen) is None
        outing = group(label, label, "OAKFORD", sport="running", metres=metres)
        assert name(store, outing) == f"Oakford {label}"
        assert name(store, replace(outing, metres=10000)) is None


@pytest.mark.parametrize(
    "line",
    ["CLASSIC MOTORS", "LUNE TOUR", "DUNE CHALLENGE", "SFIDA SPORT", "KLASSIKER SPORT"],
)
def test_a_repeated_shop_sign_still_needs_evidence_of_an_event(store, line):
    outing = group(line, line, line, sport="cycling")
    assert name(store, outing) is None
    assert name(store, group(line, line, "START", sport="cycling")) == line.title()


def test_a_current_date_or_course_sign_can_confirm_an_ambiguous_heading(store):
    sign = "WEST CLASSIC"
    assert name(store, group(sign, sign + " 2028", sport="cycling")) is None
    for extra in (" 2031", "|FINISH|2028"):
        assert name(store, group(sign, sign + extra, sport="cycling")) == "West Classic"
    assert name(store, group("OAKFORD CLASSIC", sport="cycling")) == "Oakford Classic"


def test_a_line_break_cannot_turn_a_half_into_a_full_marathon(store):
    labels = ("MEIA|MARATONA", "MEIA|MARATONA", "PONTEVERDE")
    outing = group(*labels, sport="running", metres=42195, town="Ponteverde")
    assert name(store, outing) is None
    assert name(store, replace(outing, metres=21100)) == "Ponteverde Meia Maratona"


def test_a_distance_can_join_the_local_spelling_of_the_recorded_town(store):
    day = group(
        "ROMA", "MEZZA MARATONA", "MEZZA MARATONA", sport="running", metres=21100, town="Rome"
    )
    assert name(store, day) == "Rome Mezza Maratona"


@pytest.mark.parametrize("line", ["TRIATHLON CHALLENGE", "HALF TRIATHLON", "FULL TRIATHLON"])
def test_a_sport_word_and_a_qualifier_still_lack_a_name(store, line):
    day = group(*([line] * 3), "FINISH", sport="triathlon")
    assert name(store, day) is None
