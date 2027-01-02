"""Public venue searches use the recorded sport and a verified public site."""

from datetime import datetime

import pytest

from immich_memories.analysis.events.finder import Outing, find_event
from immich_memories.analysis.events.search import Result

VENUE = "Vélodrome de Clairbois"
START = datetime(2024, 5, 12, 9)


class _Search:
    def __init__(self, *results: Result) -> None:
        self.results = list(results)
        self.asked: list[str] = []

    def search(self, query: str, region: str) -> list[Result]:
        self.asked.append(query)
        return self.results


def _ride() -> Outing:
    return Outing(
        START,
        ("Oakford",),
        "fr",
        ("fr",),
        sport="cycling",
        venue=VENUE,
        signs=("Private voucher",),
        places=("Hillford",),
    )


def test_local_venue_search_uses_no_picture_text_or_neighbouring_town():
    search = _Search()
    find_event(_ride(), search=search, read=lambda _: None, ask=None)
    assert search.asked[0] == f"cyclisme {VENUE} dimanche 12 mai 2024"
    assert all(VENUE in q and "ford" not in q and "Private" not in q for q in search.asked)


def test_recorded_laps_and_a_public_calendar_can_prove_the_name_without_a_banner(tmp_path):
    from immich_memories.analysis.events.recognise import Group, Lookup, recognise
    from immich_memories.config.loader import Config
    from immich_memories.db import open_store

    config = Config()
    config.database.url = f"sqlite:///{tmp_path / 'store.db'}"
    store = open_store(config)
    search = _Search(
        Result(f"Roues Libres | {VENUE}", "https://race.example", "Cyclisme"),
        Result(f"Calendrier | {VENUE}", "https://events.example", "Roues Libres"),
    )
    pages = {
        "https://race.example": f"Roues Libres au {VENUE} : cyclisme",
        "https://events.example": f"12 mai 2024 · Roues Libres · vélo · {VENUE}",
    }
    ride = _ride()
    group = Group(("picture",), (START, START), (), ride.towns, outing=ride, sport=ride.sport)
    lookup = Lookup("test", lambda q: find_event(q, search=search, read=pages.get, ask=None))
    event = recognise(store, group, None, lookup)
    assert (event.shown, event.page) == ("Roues Libres", "https://events.example")
    assert len(search.asked) == 1


@pytest.mark.parametrize(
    "entry",
    [
        f"Roues Libres · karting · {VENUE} · 12 mai 2024",
        "Roues Libres · vélo · Vélodrome de Montbois · 12 mai 2024",
        f"Roues Libres · vélo · {VENUE} · 12 mai 2023",
        f"Roues Libres · vélo · {VENUE} · 12 mai · archive de 2024",
        f"Roues Libres · vélo · {VENUE} · 13 mai 2024. Rallye du soir · 12 mai 2024",
        f"Roues Libres · vélo · {VENUE}\nSoirée karting 12 mai 2024",
        f"Autre nom · vélo · {VENUE} · 12 mai 2024",
    ],
)
def test_the_same_entry_must_give_the_label_venue_sport_and_full_date(entry):
    search = _Search(
        Result(f"Roues Libres | {VENUE}", "https://race.example", ""),
        Result(f"Calendrier | {VENUE}", "https://events.example", "Roues Libres"),
    )
    finding = find_event(
        _ride(), search=search, read={"https://events.example": entry}.get, ask=None
    )
    assert finding.page is None


@pytest.mark.parametrize(
    "heading",
    [
        "Calendrier 2024",
        "Cycling Event",
        "Buy tickets now",
        "Buy Tickets Now",
        "Event Calendar",
        "Roues Libres",
        "Rendez-vous à vélo",
        "Week-end ...",
    ],
)
def test_a_search_heading_is_not_on_its_own_an_event_label(heading):
    search = _Search(Result(f"{heading} | {VENUE}", "https://race.example", ""))
    page = f"{heading} · vélo · {VENUE} · 12 mai 2024"
    found = find_event(_ride(), search=search, read=lambda _: page, ask=None)
    assert (found.name, found.page) == (None, None)


@pytest.mark.parametrize(
    ("heading", "proven"),
    [
        ("Roues d Or Clairbois 2024-05-12", True),
        ("Clairbois — Roues d’Or 12 mai 2024", True),
        ("Roues d Or Vélodrome 2024-05-12", False),
        ("Roues d Or Clairbois 2024-05-13", False),
        ("Roues d Or Clairbois 2024-05-13 et 2024-05-12", False),
        ("Roues d Or Clairboiserie 2024-05-12", False),
    ],
)
def test_a_dated_independent_heading_can_confirm_the_venues_own_page(heading, proven):
    primary = Result(f"Roues d'Or: vélo au {VENUE}", "https://clairbois.example", "")
    secondary = Result(heading, "https://press.example", "Cycling")

    class _LocalThenEnglish(_Search):
        def search(self, query: str, region: str) -> list[Result]:
            self.asked.append(query)
            return [primary] if region == "fr-fr" else [secondary]

    page = f"{primary.title}\nRoues d'Or\nPortes ouvertes au {VENUE}"
    search = _LocalThenEnglish()
    found = find_event(_ride(), search=search, read={primary.url: page}.get, ask=None)
    if not proven:
        assert found.page is None
        return
    assert (found.name, found.page) == ("Roues d'Or", primary.url)
    assert len(search.asked) == 2
    assert found.pages == [primary.url]


@pytest.mark.parametrize(
    ("details", "expected"),
    [
        ("09:02 · 35 km", "Roues Libres"),
        ("09:02 · 85 km", None),
        ("18:30 · 35 km", None),
    ],
)
def test_one_venue_candidate_must_still_fit_the_recording(details, expected):
    from dataclasses import replace

    ride = replace(_ride(), local_start=START, metres=35000)
    search = _Search(
        Result(f"Roues Libres | {VENUE}", "https://race.example", "Cyclisme"),
        Result(f"Calendrier | {VENUE}", "https://events.example", "Roues Libres"),
    )
    page = f"12 mai 2024 · Roues Libres · vélo · {VENUE} · {details}"
    found = find_event(ride, search=search, read={"https://events.example": page}.get, ask=None)
    assert found.name == expected


@pytest.mark.parametrize(
    ("text", "sport", "metres"),
    [
        ("12/05/2024 · bib 147 · 10 / 25 / 50 km", "running", (10000, 25000, 50000)),
        ("Distances: 9,5 km, 21.1km, 9.5 KM", "running", (9500, 21100)),
        ("10/20/40 km", "cycling", (10000, 20000, 40000)),
        ("Half marathon 21,1 km", "running", (21100,)),
        ("Course 10, 20 and 30K", "running", (10000, 20000, 30000)),
        ("21K • 10 kilometres • 5 km", "running", (5000, 10000, 21000)),
        ("GRAVEL 60 - 90 - 120 km", "cycling", (60000, 90000, 120000)),
        ("09:30 - 25 km · bib 42 - 12 km", "running", (12000, 25000)),
        ("12/05/2024, 09:00 · Bib 1007 · 35 km/h", "cycling", ()),
        ("2024 - 20 km · D+ 1350 m", "hiking", (20000,)),
        ("Full marathon / half marathon / 10k", "running", (10000, 21097.5, 42195)),
        ("Semi-marathon", "running", (21097.5,)),
        ("Bike marathon 35 / 70 km", "cycling", (35000, 70000)),
    ],
)
def test_advertised_courses_keep_the_unit_and_ignore_unrelated_numbers(text, sport, metres):
    from immich_memories.analysis.events.advertised_courses import advertised_courses

    assert advertised_courses(text, sport) == metres


@pytest.mark.parametrize(
    ("measured", "matched", "low"),
    [(24950, 25000, False), (17000, None, True), (50000, None, True)],
)
def test_the_recording_picks_a_course_without_renaming_the_event(measured, matched, low):
    from dataclasses import replace

    ride = replace(_ride(), venue="", metres=measured, banner_names=("River Classic",))
    url = "https://events.example/ride"
    search = _Search(Result("River Classic", url, ""))
    page = (
        "River Classic · cycling · Oakford · 12 May 2024\n"
        "Courses: 10 / 25 / 40 km\n"
        "Lake Race · cycling · Oakford · 12 May 2024 · 17 km and 50 km"
    )

    found = find_event(ride, search=search, read=lambda _: page, ask=None)

    assert (found.name, found.page) == ("River Classic", url)
    assert found.course_metres == (10000, 25000, 40000)
    assert found.course_match is not None
    assert (found.course_match.confidence == "low") is low
    if matched is not None:
        assert found.course_match.metres == matched
    assert all(str(measured) not in query for query in search.asked)


def test_an_event_page_can_list_courses_without_a_recording():
    from dataclasses import replace

    outing = replace(_ride(), venue="", sport="running", banner_names=("Forest Trail",))
    url = "https://events.example/trail"
    search = _Search(Result("Forest Trail", url, ""))
    page = "Forest Trail · running · Oakford · 12 May 2024 · 10 km, 21,1 km"
    found = find_event(outing, search=search, read=lambda _: page, ask=None)
    assert found.course_metres == (10000, 21100)
    assert found.course_match is None


@pytest.mark.parametrize(
    ("other", "series"),
    [
        (f"19 mai 2024 · Roues Libres · vélo · {VENUE}", True),
        (f"12 mai 2024 · Roues Libres · vélo · {VENUE}", False),
        (f"19 mai 2024 · Roues Neuves · vélo · {VENUE}", False),
        (f"19 mai 2024 · Roues Libres · running · {VENUE}", False),
        ("19 mai 2024 · Roues Libres · vélo · Vélodrome de Montbois", False),
        (f"19 mai 2025 · Roues Libres · vélo · {VENUE}", False),
        (f"19 au 21 mai 2025 · Roues Libres · vélo · {VENUE}", False),
        (f"19 mai 2025 - 21 mai 2025 · Roues Libres · vélo · {VENUE}", False),
        (f"19 mai 2025 et 21 mai 2025 · Roues Libres · vélo · {VENUE}", True),
        (
            f"2025-05-04 · Roues Libres · vélo · {VENUE}\n"
            f"2025-06-08 · Roues Libres · vélo · {VENUE}",
            True,
        ),
    ],
)
def test_only_separate_sessions_of_the_same_event_make_a_series(other, series):
    search = _Search(
        Result(f"Roues Libres | {VENUE}", "https://race.example", "Cyclisme"),
        Result(f"Calendrier | {VENUE}", "https://events.example", "Roues Libres"),
    )
    page = f"12 mai 2024 · Roues Libres · vélo · {VENUE}\n{other}"
    found = find_event(_ride(), search=search, read={"https://events.example": page}.get, ask=None)
    assert found.name == "Roues Libres"
    assert found.multiple_dates is series


@pytest.mark.parametrize(
    ("heading", "detail", "series"),
    [
        ("Cycling at Clairbois for Roues Libres", "2026. Five Tuesday evenings.", True),
        ("Cycling at Clairbois for Roues Libres", "A weekly event.", True),
        ("Cycling at Clairbois for Roues Libres", "Three consecutive evenings.", False),
        ("Cycling at Clairbois for Roues Libres", "Annual ride, 2025 and 2026.", False),
        ("Cycling at Montbois for Roues Libres", "2026. Five Tuesday evenings.", False),
        ("Cycling at Clairbois for Roues Neuves", "2026. Five Tuesday evenings.", False),
    ],
)
def test_a_programme_can_show_a_series_but_cannot_date_this_session(heading, detail, series):
    primary = Result(f"Roues Libres: vélo au {VENUE}", "https://clairbois.example", "")
    programme = Result(heading, "https://calendar.example", detail)
    dated = Result("Roues Libres Clairbois 2024-05-12", "https://press.example", "Cycling")
    page = f"{primary.title}\nRoues Libres\nPortes ouvertes au {VENUE}"
    for dated_results in [(), (dated,)]:
        found = find_event(
            _ride(),
            search=_Search(primary, programme, *dated_results),
            read={primary.url: page}.get,
            ask=None,
        )
        assert found.page == (primary.url if dated_results else None)
        assert found.multiple_dates is bool(series and dated_results)


def test_another_race_cannot_supply_a_missing_date_even_when_only_one_name_was_suggested():
    from dataclasses import replace

    ride = replace(_ride(), venue="", banner_names=("River Classic",))
    page = "River Classic · cycling · Oakford · 19 May 2024\nLake Race · cycling · Oakford · 12 May 2024"
    found = find_event(
        ride,
        search=_Search(Result("River Classic", "https://events.example/ride", "")),
        read=lambda _: page,
        ask=None,
    )
    assert found.page is None


def test_a_previous_edition_cannot_supply_a_course():
    from dataclasses import replace

    ride = replace(_ride(), venue="", metres=80000, banner_names=("River Classic",))
    page = "River Classic · cycling · Oakford · 12 May 2024 · 40 km\nRiver Classic · cycling · Oakford · 14 May 2023 · 80 km"
    found = find_event(
        ride,
        search=_Search(Result("River Classic", "https://events.example/ride", "")),
        read=lambda _: page,
        ask=None,
    )
    assert found.course_metres == (40000,)
    assert found.course_match and found.course_match.confidence == "low"
    assert not found.multiple_dates


def test_a_multi_day_race_in_one_year_is_still_one_edition():
    from dataclasses import replace

    ride = replace(_ride(), venue="", banner_names=("River Classic",))
    page = "River Classic · cycling · Oakford · 10-13 May 2024"
    found = find_event(
        ride,
        search=_Search(Result("River Classic", "https://events.example/ride", "")),
        read=lambda _: page,
        ask=None,
    )
    assert found.page
    assert not found.multiple_dates


@pytest.mark.parametrize("separator", [". ", "; "])
def test_adjacent_entries_on_one_line_cannot_swap_dates(separator):
    from dataclasses import replace

    ride = replace(_ride(), venue="", metres=80000, banner_names=("River Classic",))
    page = f"River Classic · cycling · Oakford · 19 May 2024 · 40 km{separator}Lake Race · 12 May 2024 · 80 km"
    found = find_event(
        ride,
        search=_Search(Result("River Classic", "https://events.example/ride", "")),
        read=lambda _: page,
        ask=None,
    )
    assert found.page is None


def test_a_separate_deadline_is_not_a_second_session():
    from dataclasses import replace

    ride = replace(_ride(), venue="", banner_names=("River Classic",))
    page = "River Classic · cycling · Oakford · 12 May 2024. Registration closes 1 May 2024."
    found = find_event(
        ride,
        search=_Search(Result("River Classic", "https://events.example/ride", "")),
        read=lambda _: page,
        ask=None,
    )
    assert found.page
    assert not found.multiple_dates


def _article(page: str):
    ride = Outing(
        START, ("Oakford",), "fr", ("fr",), sport="cycling", banner_names=("Roues Libres",)
    )
    site = _Search(Result("Roues Libres", "https://race.example", ""))
    return find_event(ride, search=site, read=lambda _: page, ask=None)


def test_an_article_can_give_the_sport_apart_from_the_name():
    page = (
        "Roues Libres\n"
        "Roues Libres revient à Oakford le 12 mai 2024.\n"
        "Une course cycliste ouverte à tous.\n"
        "Le départ de Roues Libres est devant la gare.\n"
        "Le 14 mai 2023, Roues Libres partait du parc."
    )
    found = _article(page)
    assert (found.name, found.page) == ("Roues Libres", "https://race.example")


@pytest.mark.parametrize(
    "deadline",
    ["Registration closes", "Fin des inscriptions", "Inschrijvingen sluiten", "Anmeldeschluss"],
)
def test_an_articles_registration_deadline_is_not_another_race(deadline):
    page = (
        "Roues Libres\n"
        "Roues Libres returns to Oakford on 12 May 2024.\n"
        "The cycling race covers 21 km.\n"
        f"{deadline} 1 May 2024.\n"
        "Roues Libres starts at the station."
    )
    assert _article(page).course_metres == (21000,)


def test_one_cyclist_in_an_article_about_a_car_rally_cannot_prove_a_ride():
    page = (
        "Roues Libres\n"
        "Roues Libres revient à Oakford le 12 mai 2024.\n"
        "Un rallye automobile ouvert à tous. Un cycliste donnera le départ.\n"
        "Le départ de Roues Libres est devant la gare.\n"
        "Le 14 mai 2023, Roues Libres partait du parc."
    )
    assert _article(page).page is None


@pytest.mark.parametrize(
    ("day", "url", "courses"), [(19, None, ()), (12, "https://race.example", (21000,))]
)
def test_a_repeated_heading_cannot_borrow_a_neighbours_date_or_course(day, url, courses):
    page = (
        "Roues Libres\n"
        f"Roues Libres · vélo · Oakford · {day} mai 2024 · 21 km\n"
        "Roues Libres programme\n"
        "Lac Bleu · vélo · Oakford · 12 mai 2024 · 50 km"
    )
    found = _article(page)
    assert (found.page, found.course_metres) == (url, courses)


@pytest.mark.parametrize(
    "day, name, metres", [(12, "Roues Libres", 21000), (19, "Lac Bleu", 50000)]
)
def test_each_calendar_row_proves_its_own_race_and_distance(day, name, metres):
    ride = Outing(START.replace(day=day), ("Oakford",), "fr", ("fr",), sport="cycling")
    site = _Search(Result("Calendrier", "https://calendar.example", "Roues Libres et Lac Bleu"))
    page = (
        "Roues Libres · vélo · Oakford · 12 mai 2024 · 21 km\n"
        "Lac Bleu · vélo · Oakford · 19 mai 2024 · 50 km"
    )
    found = find_event(
        ride,
        search=site,
        read=lambda _: page,
        ask=lambda _: '{"events": ["Roues Libres", "Lac Bleu"]}',
    )
    assert (found.name, found.course_metres) == (name, (metres,))


@pytest.mark.parametrize("past", ["En 2023", "En 2023, contrairement à 2024"])
def test_an_article_only_offers_distances_from_this_edition(past):
    page = (
        "Roues Libres\n"
        "Roues Libres · vélo · Oakford · 12 mai 2024\n"
        "Le parcours fait 21 km cette année.\n"
        f"{past}, le parcours de Roues Libres faisait 50 km."
    )
    assert _article(page).course_metres == (21000,)


@pytest.mark.parametrize("past", ["Le 14 mai 2023", "En 2023"])
def test_last_years_ride_cannot_prove_this_years_sport(past):
    page = (
        "Roues Libres\n"
        "Roues Libres revient à Oakford le 12 mai 2024.\n"
        "Cette année, Roues Libres propose une randonnée.\n"
        f"{past}, Roues Libres proposait une course cycliste à vélo."
    )
    assert _article(page).page is None


@pytest.mark.parametrize("heading", ["Résultats", "Roues Libres et autres résultats"])
def test_a_single_mention_in_a_list_of_results_cannot_borrow_the_sport(heading):
    page = (
        f"{heading}\n"
        "Roues Libres · Oakford · 12 mai 2024\n"
        "Lac Bleu · course cycliste · Oakford · 19 mai 2024"
    )
    assert _article(page).page is None
