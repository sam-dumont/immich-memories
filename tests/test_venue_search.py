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
