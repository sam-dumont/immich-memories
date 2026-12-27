"""Reading, proving and showing an event's name. Every town, race and page here is invented."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from immich_memories.analysis.events.film import ask_the_reader
from immich_memories.analysis.events.finder import Outing, find_event
from immich_memories.analysis.events.proof import proves
from immich_memories.analysis.events.recognise import event_title, tidy
from immich_memories.analysis.events.records import Event, join, keep_event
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
from immich_memories.config.loader import Config
from immich_memories.db import open_store
from immich_memories.generate import GenerationParams
from immich_memories.generate_captions import prepare_location_captions
from immich_memories.processing.assembly_config import AssemblyClip, TitleScreenSettings
from immich_memories.timeperiod import DateRange
from immich_memories.titles.film_title import resolve_film_title

DAY = date(2024, 5, 12)
NOON = datetime(2024, 5, 12, 12)


def _signs(*signs: str, proves: bool = True) -> list[SignPicture]:
    return [
        SignPicture(f"p{i}", NOON + timedelta(minutes=20 * i), tuple(said.split("\n")), proves)
        for i, said in enumerate(signs)
    ]


# --- signs --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("sign", "name"),
    [
        ("OAKFORD\nTRAIL", "Oakford Trail"),
        ("LA BRISTLE\nTRAIL 2024", "La Bristle Trail"),
        ("20 KM\nDE OAKFORD", "20 km de Oakford"),
        ("10.30 KM\nOAKFORD", "10,30 km Oakford"),
        # Words nobody can account for: a sponsor, a slogan, a person on a bib.
        ("OAKFORD TRAIL BANK OF ELSEWHERE", None),
        ("LA JANE\nTRAIL", None),
        ("MARATHON", None),
    ],
)
def test_a_name_is_read_only_when_every_word_is_accounted_for(sign, name):
    read = name_on_signs(_signs(sign, sign, sign), {"Oakford"}, {"Jane Example"})

    assert (read.name if read and read.sure else None) == name


@pytest.mark.parametrize(
    ("sign", "name"),
    [("BXL\nFESTIVAL", "BXL Festival"), ("BRUXELLES\nFESTIVAL", "Bruxelles Festival")],
)
def test_a_town_under_another_of_its_names_is_written_as_on_the_sign(sign, name):
    read = name_on_signs(_signs(sign, sign, sign), {"Brussels"})

    assert read is not None
    assert read.name == name


@pytest.mark.parametrize("pictures", [1, 2])
def test_a_banner_alone_never_names_an_event(pictures):
    """#1040, whose one exception is several pictures of one outing agreeing."""
    read = name_on_signs(_signs(*["OAKFORD\nTRAIL"] * pictures), {"Oakford"})

    assert read is not None
    assert not read.sure
    assert read.names == ("Oakford Trail",)


# Every place the fake map knows, and whether it is near the outing.
_MAP = {"oakford": ("Oakford", True), "farhampton": ("Farhampton", False)}


@pytest.mark.parametrize(
    ("sign", "places"),
    [
        ("FARHAMPTON OAKFORD\nSTART", ("Farhampton", "Oakford")),
        ("FARHAMPTON\nOAKFORD\nARRIVÉE", ("Farhampton", "Oakford")),
        # No start or finish: a signpost.
        ("FARHAMPTON\nOAKFORD", ()),
        # One town and a start say no name; a word that is no place is a sponsor or a person.
        ("OAKFORD\nSTART", ()),
        ("BANKSY OAKFORD\nFINISH", ()),
        # Nowhere near where the pictures were taken.
        ("FARHAMPTON FARHAMPTON\nFINISH", ()),
        # A departure board has times.
        ("DEPART\n10:12 FARHAMPTON\n10:20 OAKFORD", ()),
    ],
)
def test_places_on_a_start_or_finish_sign_are_read(sign, places):
    assert places_on_start_signs(_signs(sign), _MAP.get).places == places


def test_a_persons_name_on_a_start_sign_is_no_place():
    signs = _signs("FARHAMPTON OAKFORD\nSTART")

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
    unsure = name_on_signs(_signs(*["OAKFORD\nMARATHON"] * 3), {"Oakford"})
    half = name_on_signs(_signs(*["OAKFORD\nHALF MARATHON"] * 3), {"Oakford"})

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
    signs = _signs(*["20 KM\nDE OAKFORD"] * 3, "0 KM\nDE OAKFORD")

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
    assert search.asked == ["event trail Oakford Sunday 12 May 2024"]


def test_the_question_says_the_sport_the_distance_and_the_places_on_the_start_sign():
    outing = replace(
        OUTING,
        signs=("20 km",),
        sport="cycling",
        places=("Farhampton", "Oakford"),
        languages=("fr",),
    )
    search = _Search()

    find_event(outing, search=search, read=lambda _url: None, ask=lambda _prompt: "{}")

    assert search.asked == [
        "cyclo vélo 20 km Farhampton Oakford dimanche 12 mai 2024",
        # The town's own page calls it an event, whatever the sport.
        "événement 20 km Farhampton Oakford dimanche 12 mai 2024",
    ]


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
        read=lambda _url: "Oakford Trail, 12 May 2024, Oakford",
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
