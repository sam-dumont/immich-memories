"""Reading, proving and showing an event's name. Every town, race and page here is invented."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Iterable, Iterator
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from immich_memories.analysis.events.film import ask_the_reader
from immich_memories.analysis.events.finder import Outing, find_event
from immich_memories.analysis.events.proof import proves
from immich_memories.analysis.events.recognise import event_title, tidy
from immich_memories.analysis.events.records import Event, events_by_picture, join, keep_event
from immich_memories.analysis.events.search import (
    DuckDuckGo,
    Result,
    SearchUnavailable,
    is_public,
    read_page,
    results_in,
)
from immich_memories.analysis.events.signs import SignPicture, length_stands, name_on_signs
from immich_memories.analysis.events.sport import sport_shown
from immich_memories.analysis.events.start_signs import places_on_start_signs
from immich_memories.analysis.events.words import town_words
from immich_memories.config.loader import Config
from immich_memories.db import now_db, open_store
from immich_memories.generate import GenerationParams
from immich_memories.generate_captions import prepare_location_captions
from immich_memories.processing.assembly_config import AssemblyClip, TitleScreenSettings
from immich_memories.timeperiod import DateRange
from immich_memories.titles.film_title import resolve_film_title
from immich_memories.tracks.events import EventShot

DAY = date(2024, 5, 12)
NOON = datetime(2024, 5, 12, 12)


def _signs(*signs: str, shows: EventShot | None = EventShot.COURSE) -> list[SignPicture]:
    return [
        SignPicture(
            f"p{i}", NOON + timedelta(minutes=20 * i), tuple(said.split("\n")), True, shows, True
        )
        for i, said in enumerate(signs)
    ]


def _sure(signs: list[SignPicture], towns: Iterable[str], people: Iterable[str] = ()) -> str | None:
    read = name_on_signs(signs, towns, people)
    return read.name if read and read.sure else None


# --- signs --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("town", "sign", "name"),
    [
        # Whatever was held, and in whatever language: no word of it is known beforehand.
        ("Oakford", "OAKFORD\nTRAIL 2024", "Oakford Trail"),
        ("Oakford", "20 KM\nDE OAKFORD\n2024", "20 km de Oakford"),
        ("Oakford", "10.30 KM OAKFORD\n2024", "10,30 km Oakford"),
        ("Oakford", "OAKFORD CHILLI COOK-OFF 2024", "Oakford Chilli Cook Off"),
        ("Oakford", "2024 OAKFORD DOG SHOW", "Oakford Dog Show"),
        ("Oakford", "OAKFORD LANTERN PARADE\n12 MAY 2024", "Oakford Lantern Parade"),
        ("Oakford", "OAKFORDER WEINFEST\n12. MAI 2024", "Oakford Weinfest"),
        ("Hódmező", "HÓDMEZŐ TÖKFESZTIVÁL 2024", "Hódmező Tokfesztival"),
        ("Αλωνιά", "ΑΛΩΝΙΑ ΓΙΟΡΤΗ 2024", "Αλωνιά Γιορτη"),
        # A sponsor, a slogan and an address stand on lines of their own.
        ("Oakford", "BANK OF ELSEWHERE\nOAKFORD TRAIL 2024\nRUN FOR IT", "Oakford Trail"),
    ],
)
def test_a_town_a_word_and_the_year_name_an_event_of_any_kind(town, sign, name):
    assert _sure(_signs(sign, sign, sign), {town}) == name


@pytest.mark.parametrize(
    "sign",
    [
        "OAKFORD\nTRAIL",  # a signpost: no year
        "OAKFORD TRAIL 2019",  # last time's
        "OAKFORD BAKERY\nSINCE 1924",
        "MARATHON 2024",  # no town
        "OAKFORD 2024",  # and no more than a town
        "JANE OAKFORD 2024",  # a person of the library
        "OAKFORD ROUTE 66 2024",
        "OAKFORD TRAIL AND EVERY OTHER THING THAT IS ON THIS MONTH 2024",
        "2024",
        "",
    ],
)
def test_other_signs_name_nothing(sign):
    assert _sure(_signs(sign, sign, sign), {"Oakford"}, {"Jane Example"}) is None


def test_a_day_whose_pictures_show_no_event_has_no_name():
    """A poster for a festival, passed three times on a walk through town."""
    poster = ["OAKFORD FESTIVAL 2024"] * 3

    assert name_on_signs(_signs(*poster, shows=None), {"Oakford"}) is None
    # The name must be on a picture that shows the event.
    elsewhere = _signs(*poster, shows=None) + [
        replace(shot, asset_id=f"q{i}") for i, shot in enumerate(_signs("", "", ""))
    ]
    read = name_on_signs(elsewhere, {"Oakford"})
    assert read is not None and not read.sure


def test_without_any_caption_the_signs_speak_for_themselves():
    signs = [
        replace(shot, captioned=False) for shot in _signs(*["OAKFORD\nTRAIL 2024"] * 3, shows=None)
    ]

    assert _sure(signs, {"Oakford"}) == "Oakford Trail"
    assert _sure([replace(shot, proves=False) for shot in signs], {"Oakford"}) is None


@pytest.mark.parametrize(
    ("town", "others"),
    [
        ("Brussels", {"bruxelles", "brussel"}),
        ("Vienna", {"wien", "vienne"}),
        ("Lisbon", {"lisboa", "lissabon"}),
        ("Oakford", set()),
    ],
)
def test_a_big_town_is_known_by_its_names_in_other_languages(town, others):
    assert town_words({town}) >= {town.lower(), *others}


def test_a_town_under_another_of_its_names_is_written_as_on_the_sign():
    assert _sure(_signs(*["BRUXELLES\nFESTIVAL 2024"] * 3), {"Brussels"}) == "Bruxelles Festival"


@pytest.mark.parametrize("towns", [("Oakford", "OAKFORD"), ("OAKFORD", "Oakford")])
def test_the_first_of_two_spellings_of_a_town_is_written(towns):
    assert _sure(_signs(*["oakford\ntrail 2024"] * 3), towns) == f"{towns[0]} Trail"


@pytest.mark.parametrize("pictures", [1, 2])
def test_a_banner_alone_never_names_an_event(pictures):
    """#1040, whose one exception is several pictures of one outing agreeing."""
    read = name_on_signs(_signs(*["OAKFORD\nTRAIL 2024"] * pictures), {"Oakford"})

    assert read is not None
    assert not read.sure
    assert read.names == ("Oakford Trail",)


# Every place the fake map knows, and whether it is near the outing.
_MAP = {"oakford": ("Oakford", True), "farhampton": ("Farhampton", False)}


@pytest.mark.parametrize(
    ("sign", "places"),
    [
        ("FARHAMPTON OAKFORD", ("Farhampton", "Oakford")),
        ("FARHAMPTON\nOAKFORD", ("Farhampton", "Oakford")),
        # One town says no name; a word that is no place is a sponsor or a person.
        ("OAKFORD", ()),
        ("BANKSY OAKFORD", ()),
        # Nowhere near where the pictures were taken.
        ("FARHAMPTON FARHAMPTON", ()),
    ],
)
def test_places_on_a_start_or_finish_sign_are_read(sign, places):
    for shows in (EventShot.START, EventShot.FINISH):
        assert places_on_start_signs(_signs(sign, shows=shows), _MAP.get).places == places
    # No start or finish: a signpost, or a departure board.
    for shows in (None, EventShot.COURSE):
        assert places_on_start_signs(_signs(sign, shows=shows), _MAP.get).places == ()


def test_a_persons_name_on_a_start_sign_is_no_place():
    signs = _signs("FARHAMPTON OAKFORD", shows=EventShot.START)

    assert places_on_start_signs(signs, _MAP.get, {"Jane Farhampton"}).places == ()


@pytest.mark.parametrize(
    ("captions", "sport"),
    [
        (["Runners pass a church."] * 3, "running"),
        (["Two cyclists on a road.", "A bicycle by a wall.", "People riding bikes."], "cycling"),
        (["Hikers on a ridge."] * 3, "hiking"),
        (["Runners pass a church."] * 2, ""),
        (["Runners pass a church."] * 3 + ["A bicycle by a wall."] * 2, ""),
        (["A cat sleeps."] * 9, ""),
    ],
)
def test_the_sport_is_what_several_pictures_clearly_show(captions, sport):
    assert sport_shown(captions) == sport


def test_a_marathon_is_sure_only_with_its_length():
    unsure = name_on_signs(_signs(*["OAKFORD\nMARATHON 2024"] * 3), {"Oakford"})
    half = name_on_signs(_signs(*["OAKFORD\nHALF MARATHON 2024"] * 3), {"Oakford"})

    assert unsure is not None and not unsure.sure
    assert half is not None and half.sure


@pytest.mark.parametrize(
    ("name", "shown", "stands"),
    [
        ("oakford marathon", {"42,195"}, True),
        ("oakford marathon", {"marathon"}, False),
        ("oakford marathon", {"marathon", "21,1"}, False),
        ("oakford half marathon", {"21,1"}, True),
        ("20 km de oakford", {"20 km"}, True),
        ("20 km de oakford", {"10 km"}, False),
        ("oakford trail", set(), True),
    ],
)
def test_a_distance_in_a_name_is_a_claim(name, shown, stands):
    assert length_stands(name.split(), shown) is stands


def test_a_distance_cut_off_at_the_edge_of_a_picture_is_no_second_name():
    signs = _signs(*["20 KM\nDE OAKFORD\n2024"] * 3, "0 KM\nDE OAKFORD\n2024")

    read = name_on_signs(signs, {"Oakford"})

    assert read is not None
    assert (read.sure, read.names) == (True, ("20 km de Oakford",))


# --- proof --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("page", "proven"),
    [
        ("Oakford Trail, Sunday 12 May 2024, Oakford", True),
        ("Oakford Trail · 12/05/2024 · Oakford", True),
        ("Oakford Trail du 11 au 13 mai 2024 à Oakford", True),
        ("Oakford Trail, 14 May 2023, Oakford", False),
        ("Oakford Trail in Oakford, every May", False),
        ("Oakford Trail, 12 May 2024, Farhampton", False),
        ("Oakford Trail in Oakford" + " x" * 900 + " Other Fair 12 May 2024", False),
    ],
)
def test_a_page_proves_this_edition_at_this_place_or_nothing(page, proven):
    # The name itself holds the town, so the place asked for is another word of the page.
    places = ["Oakford"] if "Farhampton" not in page else ["Millbrook"]
    assert proves(page, name="Oakford Trail", day=DAY, places=places) is proven


# --- the search ---------------------------------------------------------------------------


OUTING = Outing(datetime(2024, 5, 12, 9), ("Oakford",), "gb", ("en",), ("trail",))


class _Search:
    def __init__(self, *results: Result) -> None:
        self.results = list(results)
        self.asked: list[str] = []

    def search(self, query: str, region: str) -> list[Result]:
        self.asked.append(query)
        return self.results


def test_the_reader_only_points_and_a_page_decides():
    found = Result("Oakford Trail", "https://a.example", "Oakford Trail")
    search = _Search(found)

    finding = find_event(
        OUTING,
        search=search,
        read=lambda _url: "Oakford Trail, 12 May 2024, Oakford",
        ask=lambda _prompt: '{"events": ["Oakford Trail"]}',
    )

    assert (finding.name, finding.page) == ("Oakford Trail", "https://a.example")
    assert search.asked == ["event Oakford Sunday 12 May 2024"]


@pytest.mark.parametrize(
    ("name", "description", "shown"),
    [
        ("Oakford Classic Car Rally", "Vintage cars", None),
        ("Oakford Classic", "Running race", None),
        ("Oakford Classic", "Race", None),
        ("Oakford Classic", "Car rally\nRiver Cup, cycling", None),
        ("Oakford Classic", "Cycling", "Oakford Classic"),
    ],
)
def test_a_shared_sign_word_cannot_prove_an_event_in_another_sport(
    tmp_path, name, description, shown
):
    from immich_memories.analysis.events.recognise import Group, Lookup, recognise

    config = Config()
    config.database.url = f"sqlite:///{tmp_path / 'store.db'}"
    signs = tuple(_signs("CLASSIC", "", ""))
    outing = replace(OUTING, sport="cycling", signs=())
    group = Group(
        tuple(s.asset_id for s in signs),
        (NOON, NOON + timedelta(hours=3)),
        signs,
        outing.towns,
        outing=outing,
        sport=outing.sport,
    )
    search = _Search(Result(name, "https://calendar.example", ""))
    page = f"{name}, 12 May 2024, Oakford, {description}"

    def find(request):
        return find_event(
            request,
            search=search,
            read=lambda _: page,
            ask=lambda _: f'{{"events": ["{name}"]}}',
        )

    event = recognise(open_store(config), group, None, Lookup("test", find))
    assert search.asked
    assert event.shown == shown


def test_only_the_sport_day_and_two_checked_places_leave_the_house():
    outing = replace(
        OUTING,
        signs=("20 km", "Jane Example", "51.501 -0.141"),
        sport="cycling",
        places=("Farhampton", "Oakford"),
        towns=("Oakford", "Millbrook"),
        languages=("fr",),
    )
    search = _Search(Result("Spring Ride", "https://a.example", "Spring Ride"))
    prompts: list[str] = []

    def ask(prompt: str) -> str:
        prompts.append(prompt)
        return '{"events": ["Spring Ride"]}'

    finding = find_event(
        outing,
        search=search,
        read=lambda _url: "Spring Ride, cycling, 12 May 2023, Oakford",
        ask=ask,
    )

    assert finding.page is None
    assert search.asked == [
        "cyclo vélo Farhampton Oakford dimanche 12 mai 2024",
        "cycling event Farhampton Oakford Sunday 12 May 2024",
        "cyclo vélo Farhampton Oakford 2024-05-12",
    ]
    assert prompts
    for private in (*outing.signs, "09:00", "Millbrook"):
        assert all(private not in prompt for prompt in prompts)


def test_no_search_without_a_safe_town():
    search = _Search()

    find_event(
        replace(OUTING, towns=()), search=search, read=lambda _url: None, ask=lambda _prompt: "{}"
    )

    assert search.asked == []


def test_a_retry_can_prove_the_name_without_searching_for_it():
    class _Two(_Search):
        def search(self, query: str, region: str) -> list[Result]:
            self.asked.append(query)
            return [Result("Spring Ride", f"https://{len(self.asked)}.example", "")]

    search = _Two()
    pages = {
        "https://1.example": "Spring Ride, cycling, 12 May 2024, Farhampton",
        "https://2.example": "Spring Ride, cycling, 12 May 2024, Millbrook",
    }
    finding = find_event(
        replace(OUTING, towns=("Oakford", "Millbrook"), sport="cycling"),
        search=search,
        read=pages.get,
        ask=lambda _prompt: '{"events": ["Spring Ride"]}',
    )

    assert finding.page == "https://2.example"
    assert search.asked == [
        "cycling event Oakford Millbrook Sunday 12 May 2024",
        "cycling event Oakford Millbrook 2024-05-12",
    ]


@pytest.mark.parametrize(
    ("other", "expected"),
    [
        ("River Race, 12 May 2024, Oakford", None),
        ("River Race, 12 May 2023, Oakford", "Forest Race"),
        ("River Race, 12 May 2024, Millbrook", "Forest Race"),
    ],
)
def test_two_events_need_separate_proof_and_result_order_cannot_break_a_tie(other, expected):
    pages = {
        "https://a.example": "Forest Race, 12 May 2024, Oakford",
        "https://b.example": other,
    }
    search = _Search(
        Result("Forest Race", "https://a.example", ""),
        Result("River Race", "https://b.example", ""),
    )

    finding = find_event(
        OUTING,
        search=search,
        read=pages.get,
        ask=lambda _prompt: '{"events": ["Forest Race", "River Race"]}',
    )

    assert finding.name == expected
    assert finding.page == ("https://a.example" if expected else None)
    assert finding.pages == list(pages)


def test_one_name_written_in_two_cases_is_still_one_event():
    url = "https://calendar.example"
    finding = find_event(
        OUTING,
        search=_Search(Result("River Race", url, "")),
        read=lambda _url: "River Race, 12 May 2024, Oakford",
        ask=lambda _prompt: '{"events": ["River Race", "RIVER RACE"]}',
    )

    assert (finding.name, finding.page) == ("River Race", url)


def test_one_calendar_entry_cannot_borrow_the_day_from_another():
    calendar = (
        "Forest Race, 11 May 2024, Oakford, 10 km, 10:00\n"
        "River Race, 12 May 2024, Oakford, 21,1 km, 12h30"
    )
    url = "https://calendar.example"

    finding = find_event(
        replace(OUTING, metres=10_000),
        search=_Search(Result("Forest Race and River Race", url, "")),
        read=lambda _url: calendar,
        ask=lambda _prompt: '{"events": ["Forest Race", "River Race"]}',
    )

    assert (finding.name, finding.page) == ("River Race", url)


@pytest.mark.parametrize(
    ("minute", "metres", "expected"),
    [
        (32, None, "River Race"),
        (None, 9950, "Forest Race"),
        (32, 21_200, "River Race"),
        (32, 9950, None),  # The clock and distance disagree.
        (None, 5500, None),
    ],
)
def test_a_recording_can_settle_two_events_on_a_calendar_without_leaving_home(
    minute, metres, expected
):
    outing = replace(
        OUTING,
        sport="running",
        local_start=NOON.replace(minute=minute) if minute is not None else None,
        metres=metres,
    )
    calendar = (
        "Forest Race, 12 May 2024, Oakford, running, 10 km, 10:00\n"
        "River Race, 12 May 2024, Oakford, running, 21,1 km, 12h30"
    )
    url = "https://calendar.example"
    search = _Search(Result("Forest Race and River Race", url, ""))
    prompts: list[str] = []

    def ask(prompt: str) -> str:
        prompts.append(prompt)
        return '{"events": ["Forest Race", "River Race"]}'

    finding = find_event(outing, search=search, read=lambda _url: calendar, ask=ask)

    assert (finding.name, finding.page) == (expected, url if expected else None)
    assert finding.pages == [url]
    assert search.asked == ["running race Oakford Sunday 12 May 2024"]
    assert prompts
    assert all("12:32" not in prompt and str(metres) not in prompt for prompt in prompts)


def test_the_second_question_shows_the_reader_only_what_it_found():
    class _Two(_Search):
        def search(self, query: str, region: str) -> list[Result]:
            self.asked.append(query)
            title = "Ride calendar" if len(self.asked) == 1 else "Oakford Trail"
            return [Result(title, f"https://{len(self.asked)}.example", title)]

    prompts: list[str] = []

    def ask(prompt: str) -> str:
        prompts.append(prompt)
        return '{"events": []}' if "calendar" in prompt else '{"events": ["Oakford Trail"]}'

    finding = find_event(
        replace(OUTING, sport="running"),
        search=_Two(),
        read=lambda _url: "Oakford Trail, 12 May 2024, Oakford, running",
        ask=ask,
    )

    assert finding.page == "https://2.example"
    assert len(prompts) == 2


@pytest.mark.parametrize("answer", ['{"events": ["Made Up Run"]}', '{"events": []}', "no idea"])
def test_a_name_the_results_do_not_hold_is_no_name(answer):
    finding = find_event(
        OUTING,
        search=_Search(Result("Oakford Trail", "https://a.example", "")),
        read=lambda _url: "Oakford Trail, 12 May 2024, Oakford",
        ask=lambda _prompt: answer,
    )

    assert finding.name is None


def test_no_more_than_three_searches_and_four_pages():
    search = _Search(
        *(Result("Oakford Trail", f"https://{i}.example", "Oakford Trail") for i in range(9))
    )

    finding = find_event(
        OUTING,
        search=search,
        read=lambda _url: "Oakford Trail, some other year",
        ask=lambda _prompt: '{"events": ["Oakford Trail"]}',
    )

    assert finding.page is None
    assert len(search.asked) <= 3
    assert len(finding.pages) == 4


def _web(answer) -> httpx.Client:
    # WHY: the search site and the pages are the internet.
    return httpx.Client(transport=httpx.MockTransport(answer))


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(429),
        httpx.Response(202, text="<div class='anomaly-modal'>"),
        httpx.Response(200, text="complete the following challenge"),
    ],
)
def test_a_refusal_ends_the_search_for_a_day(answer):
    asked: list[httpx.Request] = []

    def refuse(request: httpx.Request) -> httpx.Response:
        asked.append(request)
        return answer

    search = DuckDuckGo(_web(refuse), sleep=lambda _s: None)
    for _ in range(2):
        with pytest.raises(SearchUnavailable) as refused:
            search.search("anything", "gb-en")
        assert refused.value.pause == timedelta(days=1)
    assert len(asked) == 1


def test_searches_are_spaced_out():
    waits: list[float] = []
    search = DuckDuckGo(_web(lambda _r: httpx.Response(200, text="")), sleep=waits.append)
    search.search("one", "gb-en")
    search.search("two", "gb-en")

    assert len(waits) == 1
    assert waits[0] > 3


def test_results_leave_advertisements_out_and_unwrap_links():
    page = (
        '<div class="result result--ad"><a class="result__a" href="https://ad.example">Ad</a></div>'
        '<div class="result"><a class="result__a"'
        ' href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fa.example%2F">Oakford &amp; <b>Trail</b></a>'
        '<a class="result__snippet">On <b>Sunday</b></a></div>'
    )

    assert results_in(page) == [Result("Oakford & Trail", "https://a.example/", "On Sunday")]


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/",
        "http://192.168.1.2/",
        "http://localhost/",
        "file:///etc/passwd",
        "http://user@127.0.0.1/",
        "http://127.0.0.1:8080/",
        "http://[::1]/",
    ],
)
def test_nothing_on_this_network_is_read(url):
    assert not is_public(url)


def test_a_page_that_redirects_inside_is_not_followed():
    asked: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        return httpx.Response(302, headers={"location": "http://192.168.1.1/"})

    page = read_page(_web(answer), "https://a.example/", allowed=lambda url: "192" not in url)

    assert page is None
    assert asked == ["https://a.example/"]


class _Trickle(httpx.SyncByteStream):
    """A server that never stops answering, one byte at a time: no single read is ever late."""

    def __init__(self) -> None:
        self.sent = 0

    def __iter__(self) -> Iterator[bytes]:
        for self.sent in range(1, 200):
            time.sleep(0.02)
            yield b"."


def test_a_page_that_trickles_is_given_up_at_its_time():
    body = _Trickle()
    web = _web(lambda _r: httpx.Response(200, headers={"content-type": "text/html"}, stream=body))

    page = read_page(
        web, "https://a.example/", until=time.monotonic() + 0.1, allowed=lambda _url: True
    )

    assert page is None
    assert body.sent < 50


def test_a_search_that_trickles_is_no_answer_at_its_time():
    body = _Trickle()
    web = _web(lambda _r: httpx.Response(200, stream=body))

    with pytest.raises(SearchUnavailable):
        DuckDuckGo(web, until=time.monotonic() + 0.1).search("anything", "gb-en")

    assert body.sent < 50


def test_no_question_is_sent_after_the_time_is_up():
    asked: list[httpx.Request] = []
    search = DuckDuckGo(
        _web(lambda r: asked.append(r) or httpx.Response(200)), until=time.monotonic() - 1
    )

    with pytest.raises(SearchUnavailable):
        search.search("anything", "gb-en")

    assert asked == []


def test_a_reader_that_never_ends_is_no_answer_at_its_time(monkeypatch):
    async def never(*_args, **_options) -> str:
        await asyncio.sleep(30)
        return "{}"

    # WHY: the reader is a language model on another machine.
    monkeypatch.setattr("immich_memories.analysis.llm.query.query_llm", never)
    started = time.monotonic()

    with pytest.raises(SearchUnavailable):
        ask_the_reader(Config(), "which event?", 0.1)

    assert time.monotonic() - started < 10


def test_a_page_is_its_title_and_text():
    markup = (
        "<html><head><title>Oakford Trail</title><style>x</style></head>"
        "<body><nav>Menu</nav><p>12 May</p><script>y</script><p>Oakford</p></body></html>"
    )

    text = read_page(
        _web(lambda _r: httpx.Response(200, html=markup)),
        "https://a.example/",
        allowed=lambda _url: True,
    )

    assert text == "Oakford Trail\n12 May\nOakford"


# --- what the film shows ------------------------------------------------------------------


@pytest.mark.parametrize(
    "home,town,caption,sign,at_home,search",
    [
        ("Mossburg", "Nextdoor", "Runner with start number 714", "", False, True),
        ("Mossburg", "Nextdoor", "", "SHOP", False, False),
        ("Mossburg", "Mossburg", "Runner with start number 714", "", False, False),
        ("Mossburg", "Mossbourg", "Runner with start number 714", "", False, False),
        ("Nûx", "Nux", "Runner with start number 714", "", False, False),
        ("Nux", "NUX", "Runner with start number 714", "", False, False),
        ("Nûx", "Nextdoor", "Runner with start number 714", "", False, True),
        ("Mossburg", "Nextdoor", "Runner with start number 714", "", True, False),
        ("Mossburg", "Nextdoor", "Runners at the start line", "MOSSBURG NEXTDOOR", False, True),
    ],
)
def test_search_a_race_in_the_next_town(
    tmp_path, monkeypatch, home, town, caption, sign, at_home, search
):
    from immich_memories.analysis.events import film
    from immich_memories.analysis.events.recognise import Lookup
    from immich_memories.api.models import Place
    from tests.store.test_event_names import HOME, START, banners, captioned, picture, title

    cfg = Config()
    cfg.database.url = f"sqlite:///{tmp_path / 'store.db'}"
    cfg.trips.homebase_latitude, cfg.trips.homebase_longitude = HOME
    cfg.network.event_search = "duckduckgo"
    store = open_store(cfg)
    nearby = (HOME[0] + 0.02, HOME[1])
    pictures = [picture(f"run-{i}", i, at=nearby, town=town) for i in range(3)]
    if caption:
        captioned(store, caption, *(p.id for p in pictures))
    if at_home:
        pictures.insert(0, picture("sofa", -1, at=(HOME[0] + 0.001, HOME[1]), town=town))
    # WHY: Immich supplies the sign text, the towns on it and the name of the home base.
    immich = banners("run-0", "run-1", said=sign)
    immich.search_places.side_effect = lambda name: [
        Place(name=name.capitalize(), latitude=nearby[0], longitude=nearby[1])
    ]
    monkeypatch.setattr(film, "home_town", lambda _: home)
    # WHY: capture both the lookup and the exact questions the search site would receive.
    asked: list[Outing] = []
    monkeypatch.setattr(film, "_lookup_for", lambda *_: Lookup("test", asked.append))
    title(store, cfg, immich, pictures)

    if not search:
        assert asked == []
        return
    assert len(asked) == 1
    outing = asked[0]
    assert outing.places == (("Nextdoor",) if sign else ())
    site = _Search()
    find_event(outing, search=site, read=lambda _: None, ask=None)
    assert site.asked == [
        f"running race Nextdoor {START:%A} {START.day} {START:%B %Y}",
        f"running race Nextdoor {START.date()}",
    ]


def test_an_article_can_use_immichs_town_name_without_sending_it(tmp_path, monkeypatch):
    from immich_memories.analysis.events import film
    from immich_memories.analysis.events.recognise import Lookup
    from tests.store.test_event_names import HOME, banners, captioned, picture, title

    cfg = Config()
    cfg.database.url = f"sqlite:///{tmp_path / 'store.db'}"
    cfg.trips.homebase_latitude, cfg.trips.homebase_longitude = HOME
    cfg.network.event_search = "duckduckgo"
    store = open_store(cfg)
    pictures = [picture(f"ride-{i}", i, town="Torendreef") for i in range(3)]
    for asset in pictures:
        asset.exif_info.place_name = "Allée de la Tour"
    captioned(store, "Cyclists at the start line", *(p.id for p in pictures))
    # WHY: Immich supplies the home town and reads one word on the banner.
    immich = banners("ride-0", said="LINTKLASSIEK")
    monkeypatch.setattr(film, "home_town", lambda _: "Mossburg")
    # WHY: keep the search, the article and the reader offline.
    site = _Search(Result("Lintklassiek", "https://race.example", ""))
    page = (
        "Lintklassiek\n"
        "Lintklassiek · wielrennen in Torendreef op 12 mei 2024\n"
        "De Lintklassiek start aan het station."
    )

    def find(outing):
        return find_event(
            outing, search=site, read=lambda _: page, ask=lambda _: '{"events": ["Lintklassiek"]}'
        )

    monkeypatch.setattr(film, "_lookup_for", lambda *_: Lookup("test", find))
    shown = title(store, cfg, immich, pictures)
    assert site.asked and all("Allée de la Tour" in q and "Torendreef" not in q for q in site.asked)
    assert shown == "Lintklassiek · 2024"


def test_a_later_outing_cannot_erase_the_race_name_when_an_old_group_splits(tmp_path):
    from tests.store.test_event_names import START, banners, picture, race, title

    cfg = Config()
    cfg.database.url = f"sqlite:///{tmp_path / 'store.db'}"
    store = open_store(cfg)
    runners = race()
    later = [picture("later", 330), picture("dinner", 345)]
    pictures = runners + later
    start = START.replace(tzinfo=None)
    span = start, start + timedelta(minutes=345)
    old = Event(*span, searched_at=now_db(), searches=1)
    ids = [asset.id for asset in pictures]
    join(store, keep_event(store, old), ids, span)
    immich = banners("race-00", "race-04", "race-08")

    assert title(store, cfg, immich, pictures) == "Oakford Trail · 2024"
    found = events_by_picture(store, ids)
    assert found["race-00"].id != found["later"].id
    assert found["later"].searches == 1
    assert title(store, cfg, immich, later) is None
    assert title(store, cfg, immich, runners) == "Oakford Trail · 2024"


def test_a_busy_day_is_named_even_when_only_odd_pictures_carry_the_name(tmp_path):
    from tests.store.test_event_names import banners, picture, title

    cfg = Config()
    cfg.database.url = f"sqlite:///{tmp_path / 'store.db'}"
    outing = [picture(f"run-{i}", i) for i in range(240)]
    immich = banners("run-3", "run-119", "run-231")
    assert title(open_store(cfg), cfg, immich, outing) == "Oakford Trail · 2024"


@pytest.mark.parametrize(
    "reader,source,held,signs,expected,reads",
    [
        (None, None, None, 3, "Oakford Trail · 2024", True),
        (1, None, None, 3, "Oakford Trail · 2024", True),
        (None, None, None, 1, None, True),  # Still a question, but a search isn't due.
        (2, None, None, 3, None, False),
        (None, "signs", "Ridge Run", 3, "Ridge Run · 2024", False),
        (None, "owner", "Our Run", 3, "Our Run · 2024", False),
        (None, "owner", None, 3, None, False),
    ],
)
def test_only_an_old_unsettled_outing_is_read_again(
    tmp_path, monkeypatch, reader, source, held, signs, expected, reads
):
    from immich_memories.analysis.events import film
    from tests.store.test_event_names import HOME, START, banners, race, title

    cfg = Config()
    cfg.database.url = f"sqlite:///{tmp_path / 'store.db'}"
    cfg.trips.homebase_latitude, cfg.trips.homebase_longitude = HOME
    cfg.network.event_search = "duckduckgo"
    store = open_store(cfg)
    pictures = race()
    start = START.replace(tzinfo=None)
    span = start, start + timedelta(minutes=110)
    facts = {"day": start.date().isoformat(), "towns": ["Oakford"], "signs": []}
    if reader is not None:
        facts["reader"] = reader
    previous = Event(
        *span,
        status="proven" if held else "nothing",
        name=held,
        source=source,
        searched_at=now_db(),
        searches=1,
        asked_about=facts,
    )
    join(store, keep_event(store, previous), [a.id for a in pictures], span)
    # WHY: keep both the home lookup and the search off the network.
    monkeypatch.setattr(film, "home_town", lambda _: "Home")
    monkeypatch.setattr(film, "_find", lambda *_: pytest.fail("another search"))
    immich = banners(*(picture.id for picture in pictures[1::4][:signs]))
    assert title(store, cfg, immich, pictures) == expected
    assert immich.get_asset_ocr_text.called is reads
    event = events_by_picture(store, ["race-01"])["race-01"]
    assert event.asked_about == (facts | {"reader": 2} if reads else facts)
    assert event.searches == 1


@pytest.mark.parametrize(
    ("found", "kept"),
    [
        ("Oakford Trail 2024", "Oakford Trail"),
        ("Oakford Trail - Oakford 2024", "Oakford Trail"),
        ("20 kilomètres de Oakford", "20 km de Oakford"),
    ],
)
def test_a_sites_way_of_writing_a_name_is_tidied(found, kept):
    assert tidy(found, ["Oakford"]) == kept


def test_the_title_ends_with_the_year():
    assert event_title("Oakford Trail", {2024}) == "Oakford Trail · 2024"


@pytest.mark.parametrize(
    ("memory_type", "typed", "expected"),
    [
        ("special_day", None, "Oakford Trail · 2024"),
        ("special_day", "Our big day", "Our big day"),
        ("trip", None, None),
        ("monthly_highlights", None, None),
        ("album", None, None),
    ],
)
def test_the_event_titles_a_one_outing_film_nobody_titled(memory_type, typed, expected):
    title, _subtitle, source = resolve_film_title(
        enabled=False,
        title_override=typed,
        subtitle_override=None,
        clips=[],
        config=Config(),
        memory_type=memory_type,
        date_range=DateRange(start=NOON, end=NOON),
        person_names=[],
        memory_preset_params=None,
        event=lambda: "Oakford Trail · 2024",
    )

    if expected is None:
        assert title != "Oakford Trail · 2024"
    else:
        assert title == expected
        assert source is not None and source.value == ("override" if typed else "event")


def _captions(
    tmp_path: Path, title: str | None, *, titles: bool = True, **event
) -> list[str | None]:
    config = Config()
    config.database.url = f"sqlite:///{tmp_path / 'store.db'}"
    config.title_screens.locale = "en"
    store = open_store(config)
    span = NOON, NOON + timedelta(hours=1)
    join(store, keep_event(store, Event(*span, **event)), ["race"], span)
    params = GenerationParams(
        clips=[],
        output_path=tmp_path / "out.mp4",
        config=config,
        add_place_overlay=True,
        title=title,
    )
    shown = TitleScreenSettings(enabled=titles, title_override=title)
    clips = [
        AssemblyClip(
            path=Path("/x.mp4"), duration=3.0, asset_id=name, location_name="Oakford, Norway"
        )
        for name in ("before", "race", "after")
    ]
    return [
        clip.caption_location_name
        for clip in prepare_location_captions(params, clips, title_settings=shown)
    ]


def test_a_picture_of_the_event_is_captioned_with_its_name(tmp_path):
    captions = _captions(tmp_path, "May 2024", name="Oakford Trail", status="proven")

    assert captions[1] == "Oakford Trail"
    assert "Oakford Trail" not in (captions[0], captions[2])


def test_a_name_the_title_gave_is_not_captioned_again(tmp_path):
    captions = _captions(tmp_path, "Oakford Trail · 2024", name="Oakford Trail", status="proven")

    assert "Oakford Trail" not in captions


def test_a_film_without_a_title_screen_still_says_the_name(tmp_path):
    captions = _captions(
        tmp_path, "Oakford Trail · 2024", titles=False, name="Oakford Trail", status="proven"
    )

    assert captions[1] == "Oakford Trail"


def test_a_question_is_never_shown(tmp_path):
    captions = _captions(tmp_path, None, status="question", choices=("Oakford Trail",))

    assert "Oakford Trail" not in captions


@pytest.mark.parametrize(
    "name,metres",
    [
        ("Valdeoro Media Maratón", "21,1"),
        ("Ponteverde Maratona Completa", "42,2"),
        ("Waldau Halbmarathon", "21,1"),
        ("Oakford 半程马拉松", "21,1"),
    ],
)
def test_a_distance_on_a_foreign_sign_claims_the_same_length(name, metres):
    from immich_memories.analysis.events.words import words_of

    assert length_stands(words_of(name), {metres})
    assert length_stands(words_of(name), words_of(name))
    assert not length_stands(words_of(name), {"10"})
