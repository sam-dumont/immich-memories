"""What event a film's pictures are from: worked out once, on every backend, and then kept.

Every town, race and web page here is invented. Immich, the search site, the pages and the
reader are the fakes; grouping, reading signs, proof and the store are the production code.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
import sqlalchemy as sa

from immich_memories.analysis.events import film as events
from immich_memories.analysis.events.records import (
    event_of,
    events_by_picture,
    name_by_owner,
    named_events,
    take_out,
)
from immich_memories.api.models import Asset, ExifInfo, Place
from immich_memories.config.loader import Config
from immich_memories.db.tables import descriptions
from tests.conftest import make_asset
from tests.immich_fakes import fake_immich_client

START = datetime(2024, 5, 12, 9, 0, tzinfo=UTC)
TOWN = (40.58, 22.95)
ELSEWHERE = (40.64, 23.01)
HOME = (51.90, 3.10)
OWN_CAMERA, FRIENDS_CAMERA = "Household 1", "Somebody Else's"
BANNER = "OAKFORD\nTRAIL 2024"
PAGE = (
    "<html><title>Oakford Trail</title><body><p>Oakford Trail, 12 May 2024, starts at the hall"
    " in Oakford.</p></body></html>"
)


def picture(
    name: str,
    minutes: float,
    *,
    at: tuple[float, float] | None = TOWN,
    camera: str | None = OWN_CAMERA,
    town: str = "Oakford",
    start: datetime = START,
) -> Asset:
    asset = make_asset(name, file_created_at=start + timedelta(minutes=minutes))
    exif = ExifInfo(model=camera)
    if at is not None:
        exif = ExifInfo(
            model=camera, latitude=at[0], longitude=at[1], city=town, country="United Kingdom"
        )
    return asset.model_copy(update={"exif_info": exif})


def immich_with(signs: dict[str, str] | None = None, *, version: tuple[int, int] = (2, 5)):
    """An Immich that reads these signs, and knows the household camera from many days."""
    # WHY: Immich is the external boundary.
    client = fake_immich_client()
    client.signs = dict(signs or {})
    major, minor = version
    client.get_server_info.return_value = SimpleNamespace(
        major=major, minor=minor, version_string=f"{major}.{minor}.0"
    )
    client.get_asset_ocr_text.side_effect = lambda asset_id: client.signs.get(asset_id)

    def used(**asked: object) -> SimpleNamespace:
        # The household's camera, on the thirty days before the film.
        taken = [picture(f"other-{day}", -day * 1440) for day in range(1, 31)]
        return SimpleNamespace(all_assets=taken if "taken_before" in asked else [])

    client.search_metadata.side_effect = used
    known = {"oakford": TOWN, "farhampton": (42.5, 21.0), "nextdoor": (HOME[0], HOME[1] + 0.02)}
    client.search_places.side_effect = lambda name: [
        Place(name=name.capitalize(), latitude=at[0], longitude=at[1])
        for place, at in known.items()
        if place == name
    ]
    return client


class _Trickle(httpx.SyncByteStream):
    """A server that sends a byte now and then, for far longer than a film may wait."""

    def __iter__(self) -> Iterator[bytes]:
        for _ in range(500):
            time.sleep(0.02)
            yield b"."


@dataclass
class Web:
    """A search site and the pages it finds. Counts every question."""

    pages: dict[str, str] = field(default_factory=dict)
    status: int = 200
    said: str = "Oakford Trail"
    asked: list[str] = field(default_factory=list)
    # The kind of request whose answer trickles in.
    slow: str | None = None

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.method == self.slow:
            return httpx.Response(200, headers={"content-type": "text/html"}, stream=_Trickle())
        if request.method == "POST":
            self.asked.append(request.content.decode())
            return httpx.Response(self.status, text=self._results())
        page = self.pages.get(str(request.url))
        return httpx.Response(200 if page else 404, html=page or "")

    def _results(self) -> str:
        return "".join(
            f'<div class="result"><a class="result__a" href="{url}">{self.said}</a>'
            f'<a class="result__snippet">{self.said} in Oakford</a></div>'
            for url in self.pages
        )


@pytest.fixture
def web(monkeypatch: pytest.MonkeyPatch) -> Web:
    site = Web(pages={"https://oakford.example/trail": PAGE})
    client = httpx.Client
    # WHY: the search site and its pages are the internet.
    monkeypatch.setattr(
        events.httpx,
        "Client",
        lambda **options: client(transport=httpx.MockTransport(site), **options),
    )
    monkeypatch.setattr("immich_memories.analysis.events.search.is_public", lambda _url: True)
    monkeypatch.setattr(
        events,
        "read_page",
        lambda c, url, **more: events_read_page(c, url, allowed=lambda _u: True, **more),
    )
    # WHY: the reader is a language model; it copies the first result, as asked.
    monkeypatch.setattr(events, "ask_the_reader", lambda *_: '{"events": ["Oakford Trail"]}')
    monkeypatch.setattr(events, "home_town", lambda _config: "Hometown")
    return site


events_read_page = events.read_page


@pytest.fixture
def config() -> Config:
    made = Config()
    made.trips.homebase_latitude, made.trips.homebase_longitude = HOME
    return made


@pytest.fixture
def searching(config: Config) -> Config:
    config.network.event_search = "duckduckgo"
    config.llm.enabled, config.llm.model = True, "a-reader"
    config.title_screens.llm_titles = True
    return config


def title(
    store, config: Config, immich, shown: Sequence[Asset], pool: Iterable[Asset] = ()
) -> str | None:
    clips = [SimpleNamespace(asset=asset) for asset in shown]
    return events.event_of_film(clips, pool, config=config, client=immich, store=store)


def race(count: int = 12) -> list[Asset]:
    return [picture(f"race-{i:02}", i * 10) for i in range(count)]


def captioned(store, text: str, *ids: str) -> None:
    with store.begin() as connection:
        rows = [{"asset_id": asset_id, "model": "m", "text": text} for asset_id in ids]
        connection.execute(sa.insert(descriptions), rows)


def banners(*ids: str, said: str = BANNER):
    return immich_with(dict.fromkeys(ids, said))


# --- groups -------------------------------------------------------------------------------


def test_readable_banners_name_every_picture_of_the_race(store, config):
    pictures = race()

    found = title(store, config, banners("race-00", "race-04", "race-08"), pictures[1:4], pictures)

    assert found == "Oakford Trail · 2024"
    held = events_by_picture(store, [p.id for p in pictures])
    assert {event.shown for event in held.values()} == {"Oakford Trail"}
    assert len(held) == len(pictures)


def test_a_poster_passed_three_times_on_a_walk_names_nothing(store, config):
    """Its pictures are described, and none of them shows an event."""
    captioned(store, "A street with shops", *(p.id for p in race()))
    immich = banners("race-00", "race-04", "race-08", said="OAKFORD FESTIVAL 2024")

    assert title(store, config, immich, race()) is None
    held = events_by_picture(store, ["race-00"])["race-00"]
    assert (held.status, held.choices) == ("nothing", ())


def test_a_town_the_sign_writes_in_another_language_is_the_town(store, config):
    """Immich's own list of places knows it, and nothing else is asked."""
    immich = banners("race-00", "race-04", "race-08", said="EICHFURT\nTRAIL 2024")
    immich.search_places.side_effect = lambda name: (
        [Place(name="Oakford", latitude=TOWN[0], longitude=TOWN[1])] if name == "eichfurt" else []
    )

    assert title(store, config, immich, race()) == "Eichfurt Trail · 2024"


def test_one_banner_alone_names_nothing(store, config):
    assert title(store, config, banners("race-04"), race()) is None


def test_signs_an_old_immich_cannot_read_are_read_after_its_upgrade(store, config):
    signs = dict.fromkeys(["race-00", "race-04", "race-08"], BANNER)
    immich = immich_with(signs, version=(2, 1))
    assert title(store, config, immich, race()) is None

    upgraded = banners("race-00", "race-04", "race-08")
    assert title(store, config, upgraded, race()) == "Oakford Trail · 2024"


def test_the_dinner_and_the_match_of_the_same_day_stay_out(store, config):
    pictures = race()
    match = [picture(f"match-{i}", 185 + i * 5, at=ELSEWHERE) for i in range(3)]
    dinner = [picture("dinner", 600)]
    immich = banners("race-00", "race-04", "race-08", "race-11")
    everything = [*pictures, *match, *dinner]

    assert title(store, config, immich, pictures, everything) == "Oakford Trail · 2024"

    held = events_by_picture(store, [p.id for p in everything])
    named = {asset_id for asset_id, event in held.items() if event.shown}
    assert named == {p.id for p in pictures}
    # Nor does a later film pull them in.
    title(store, config, immich, pictures, everything)
    held = events_by_picture(store, [p.id for p in everything])
    assert {i for i, event in held.items() if event.shown} == {p.id for p in pictures}


def test_a_race_with_two_quiet_hours_is_one(store, config):
    first = [picture(f"race-{i}", i * 10) for i in range(3)]
    second = [picture(f"race-{i}", 150 + i * 10) for i in range(3, 6)]

    found = title(store, config, banners("race-0", "race-3", "race-5"), [*first, *second])

    assert found == "Oakford Trail · 2024"


def test_what_was_taken_at_home_is_no_part_of_a_race_next_door(store, config):
    next_door = (HOME[0] + 0.01, HOME[1])
    pictures = [picture(f"race-{i}", i * 10, at=next_door) for i in range(9)]
    sofa = picture("sofa", 85, at=HOME)

    title(store, config, banners("race-0", "race-4", "race-8"), pictures, [*pictures, sofa])

    held = events_by_picture(store, [*(p.id for p in pictures), sofa.id])
    assert sofa.id not in held
    assert len(held) == len(pictures)


def test_a_friends_pictures_never_name_the_event_but_may_join_it(store, config):
    theirs = [picture(f"theirs-{i}", i * 30 + 5, camera=FRIENDS_CAMERA) for i in range(4)]
    saved = picture("chat-app", 50, at=None, camera=None)
    signs = dict.fromkeys([p.id for p in theirs], BANNER) | {saved.id: BANNER}
    pictures = race()

    assert title(store, config, immich_with(signs), pictures, [*pictures, *theirs, saved]) is None

    signs |= dict.fromkeys(["race-01", "race-05", "race-09"], BANNER)
    later = picture("race-20", 115)
    everything = [*pictures, later, *theirs, saved]
    assert title(store, config, immich_with(signs), pictures, everything) == "Oakford Trail · 2024"
    held = events_by_picture(store, [p.id for p in everything])
    assert {p.id for p in theirs} <= set(held)
    # The day a chat app saved it is no capture time, so it can't say it was there.
    assert saved.id not in held


def test_a_festivals_other_day_is_the_festival(store, config):
    next_day = [picture(f"day2-{i}", 1440 + i * 10) for i in range(4)]
    immich = banners("race-00", "race-04", "race-08", said="OAKFORD FESTIVAL 2024")

    found = title(store, config, immich, [*race(), *next_day])

    assert found == "Oakford Festival · 2024"


def test_the_walk_the_day_after_a_race_is_a_walk(store, config):
    next_day = [picture(f"day2-{i}", 1440 + i * 10) for i in range(4)]

    title(store, config, banners("race-00", "race-04", "race-08"), [*race(), *next_day])

    assert not any(e.shown for e in events_by_picture(store, [p.id for p in next_day]).values())


def test_two_names_on_one_race_are_a_question(store, config):
    immich = banners("race-00", "race-04", "race-08")
    immich.signs |= dict.fromkeys(["race-02", "race-06"], "OAKFORD MARATHON 2024")

    assert title(store, config, immich, race()) is None

    held = events_by_picture(store, ["race-02"])["race-02"]
    assert (held.status, held.name) == ("question", None)
    assert set(held.choices) == {"Oakford Trail", "Oakford Marathon"}


# --- searched once ------------------------------------------------------------------------


def test_a_search_whose_name_a_sign_carries_names_it_and_is_never_made_again(store, searching, web):
    immich = banners("race-04", said="TRAIL")

    assert title(store, searching, immich, race()) == "Oakford Trail · 2024"
    asked = len(web.asked)
    assert asked >= 1

    # A new process: another client, nothing remembered but the store. And a new picture.
    late = picture("late-upload", 45)
    again = title(store, searching, banners("race-04", said="TRAIL"), race(), [*race(), late])
    assert again == "Oakford Trail · 2024"
    assert len(web.asked) == asked
    held = events_by_picture(store, [late.id])[late.id]
    assert (held.shown, held.provider) == ("Oakford Trail", "duckduckgo")
    assert held.page == "https://oakford.example/trail"


def test_one_clear_sign_is_a_question_and_a_page_makes_it_the_name_of_all(store, config, web):
    immich = banners("race-04")
    assert title(store, config, immich, race()) is None
    held = events_by_picture(store, ["race-11"])["race-11"]
    assert (held.status, held.name, held.choices) == ("question", None, ("Oakford Trail",))
    assert web.asked == []

    config.network.event_search = "duckduckgo"
    config.llm.enabled, config.llm.model = True, "a-reader"
    assert title(store, config, immich, race()) == "Oakford Trail · 2024"
    assert events_by_picture(store, ["race-11"])["race-11"].shown == "Oakford Trail"


def test_places_on_a_start_sign_ask_and_a_page_that_says_them_names(
    store, searching, web, monkeypatch
):
    ridden = "FARHAMPTON OAKFORD"
    immich = banners("race-04", "race-05", said=ridden)
    captioned(store, "A rider at the start line", "race-04", "race-05", "ride-2", "ride-3")

    # A page about something else that day: the sign's places stay a question.
    monkeypatch.setattr(events, "ask_the_reader", lambda *_: '{"events": ["Oakford Trail"]}')
    assert title(store, searching, immich, race()) is None
    held = events_by_picture(store, ["race-00"])["race-00"]
    assert (held.status, set(held.choices)) == (
        "question",
        {"Oakford Trail", "Farhampton Oakford"},
    )
    assert "Farhampton" in " ".join(web.asked)

    other = START + timedelta(days=1)
    web.said = "Farhampton-Oakford Ride"
    web.pages = {"https://ride.example/": f"<p>{web.said}, 13 May 2024, finish in Oakford</p>"}
    monkeypatch.setattr(events, "ask_the_reader", lambda *_: f'{{"events": ["{web.said}"]}}')
    pictures = [picture(f"ride-{i}", i * 10, start=other) for i in range(6)]
    named = title(store, searching, banners("ride-2", "ride-3", said=ridden), pictures)
    assert named == "Farhampton-Oakford Ride · 2024"


def test_two_places_on_one_picture_ask_the_owner_and_not_the_web(store, searching, web):
    """They may be a runner's first and last name."""
    captioned(store, "A runner at the finish line", "race-04")
    title(store, searching, banners("race-04", said="FARHAMPTON OAKFORD"), race())

    assert web.asked
    assert "arhampton" not in " ".join(web.asked)
    held = events_by_picture(store, ["race-00"])["race-00"]
    assert "Farhampton Oakford" in held.choices


@pytest.mark.parametrize("beside_home", ["farhampton", "nextdoor"])
def test_home_and_the_town_beside_it_on_a_start_sign_are_never_sent(
    store, searching, web, monkeypatch, beside_home
):
    monkeypatch.setattr(events, "home_town", lambda _config: "Farhampton")
    sign = f"{beside_home} OAKFORD"

    captioned(store, "A rider at the start line", "race-04", "race-05")
    title(store, searching, banners("race-04", "race-05", said=sign), race())

    assert web.asked
    assert beside_home not in " ".join(web.asked).lower()


def test_the_sport_the_captions_show_is_sent_and_nothing_else_of_them(store, searching, web):
    captioned(store, "Jane, a runner, by a church", *(f"race-{i:02}" for i in range(4)))

    title(store, searching, banners("race-04", said="TRAIL"), race())

    assert "running+race" in web.asked[0]
    assert "Jane" not in web.asked[0]
    assert "church" not in web.asked[0]


@pytest.mark.parametrize("sign", [None, "BAKERY", "OAKFORD"])
def test_a_page_no_sign_agrees_with_is_only_a_question(store, searching, web, sign):
    captioned(store, "Runners in a race", "race-04")
    immich = banners("race-04", said=sign) if sign else immich_with()
    assert title(store, searching, immich, race()) is None

    held = events_by_picture(store, ["race-00"])["race-00"]
    assert (held.status, held.name, held.choices) == ("question", None, ("Oakford Trail",))


def test_nothing_found_is_kept_and_asked_again_only_after_weeks(store, searching, web, monkeypatch):
    captioned(store, "Runners at the start line", "race-04")
    web.pages.clear()
    now = START.replace(tzinfo=None) + timedelta(days=2)
    monkeypatch.setattr(events, "now_db", lambda: now)
    monkeypatch.setattr("immich_memories.analysis.events.recognise.now_db", lambda: now)

    def asked_at(later: timedelta) -> bool:
        before = len(web.asked)
        for module in ("film", "recognise"):
            monkeypatch.setattr(
                f"immich_memories.analysis.events.{module}.now_db", lambda: now + later
            )
        title(store, searching, immich_with(), race())
        return len(web.asked) > before

    assert asked_at(timedelta(0))
    assert not asked_at(timedelta(days=5))
    assert asked_at(timedelta(weeks=5))
    assert not asked_at(timedelta(weeks=20))
    assert asked_at(timedelta(weeks=60))
    assert not asked_at(timedelta(weeks=500))


def test_a_picture_that_shows_the_event_is_a_reason_to_ask_again(store, searching, web):
    web.pages.clear()
    title(store, searching, immich_with(), race())
    before = len(web.asked)

    title(store, searching, immich_with(), race()[:6])
    assert len(web.asked) == before

    late = picture("late-banner", 45)
    captioned(store, "Runners in a race", late.id)
    title(store, searching, immich_with(), race(), [*race(), late])
    assert len(web.asked) > before


def test_a_refusal_is_not_nothing_and_stops_every_later_search(store, searching, web):
    web.status = 429
    captioned(store, "Runners at the start line", "race-04", "other")

    assert title(store, searching, immich_with(), race()) is None
    assert len(web.asked) == 1
    held = events_by_picture(store, ["race-00"])["race-00"]
    assert (held.searches, held.searched_at) == (0, None)

    # Another outing, in what may be another process: the pause is in the store.
    other = START + timedelta(days=40)
    title(store, searching, immich_with(), [picture("other", 0, start=other)])
    assert len(web.asked) == 1


# --- a search that brought nothing --------------------------------------------------------


@pytest.fixture
def warned(caplog):
    """The warnings of the films made so far: what a run's report shows."""
    caplog.set_level(logging.WARNING, logger=events.__name__)
    return lambda: [r.getMessage() for r in caplog.records if r.name == events.__name__]


@pytest.mark.parametrize("slow", ["POST", "GET"])
def test_a_server_that_trickles_costs_the_film_its_event_and_little_time(
    store, searching, web, warned, monkeypatch, slow
):
    # WHY: the real minute, and the pause between questions, are too long for a test.
    monkeypatch.setattr(events, "_LOOKUP_SECONDS", 0.5)
    monkeypatch.setattr(events, "_ANSWER_SECONDS", 0.2)
    monkeypatch.setattr("immich_memories.analysis.events.search._SECONDS_BETWEEN", 0.0)
    web.slow = slow
    started = time.monotonic()

    assert title(store, searching, banners("race-04", said="TRAIL"), race()) is None

    assert time.monotonic() - started < 5
    # A page that can't be read is not a search without an answer.
    assert len(warned()) == (1 if slow == "POST" else 0)


@pytest.mark.parametrize(
    ("why", "said"),
    [
        ("no home", "home base"),
        ("no reader", "language model"),
        ("refused", "refused"),
        ("old immich", "text on pictures"),
    ],
)
def test_a_film_says_once_why_its_search_brought_nothing(
    store, searching, web, warned, monkeypatch, why, said
):
    immich = banners("race-04", said="TRAIL")
    if why == "no home":
        # WHY: the town's name comes from a service on the internet.
        monkeypatch.setattr(events, "home_town", lambda _config: None)
    elif why == "no reader":
        searching.llm.enabled = False
    elif why == "refused":
        web.status = 429
    else:
        immich = immich_with(version=(2, 1))
    next_day = [picture(f"day2-{i}", 1440 + i * 10) for i in range(4)]

    assert title(store, searching, immich, [*race(), *next_day]) is None

    (warning,) = warned()
    assert said in warning
    assert "Oakford" not in warning
    # The next film of these pictures has no event either, and says so too.
    title(store, searching, immich, [*race(), *next_day])
    assert len(warned()) == 2


@pytest.mark.parametrize("why", ["off", "named by its signs", "cleared by the owner", "not found"])
def test_a_film_that_misses_no_answer_says_nothing(store, searching, web, warned, why):
    immich = banners("race-04", said="TRAIL")
    if why == "off":
        searching.network.event_search = "off"
        searching.llm.enabled = False
    elif why == "named by its signs":
        searching.llm.enabled = False
        immich = banners("race-00", "race-04", "race-08")
    elif why == "cleared by the owner":
        title(store, searching, immich, race())
        event = events_by_picture(store, ["race-00"])["race-00"]
        span = event.starts_at, event.ends_at
        name_by_owner(store, event, None, [p.id for p in race()], span)
        searching.llm.enabled = False
    else:
        web.pages.clear()

    title(store, searching, immich, race())

    assert warned() == []


def test_only_public_facts_are_sent(store, searching, web):
    near_home = picture("near", 0, at=(HOME[0] + 0.02, HOME[1]), town="Hometown")
    bib = {"race-04": "TRAIL\nJANE EXAMPLE\n1234"}

    title(store, searching, immich_with(bib), race(), [near_home, *race()])

    sent = " ".join(web.asked)
    assert "Oakford" in sent
    for private in ("Hometown", "JANE", "jane", "1234", "40.5", "race-04", "09%3A00"):
        assert private not in sent


@pytest.mark.parametrize("why", ["off", "no home", "no reader"])
def test_nothing_is_asked_unless_all_of_it_is_set_up(store, searching, web, why, monkeypatch):
    if why == "off":
        searching.network.event_search = "off"
    elif why == "no home":
        monkeypatch.setattr(events, "home_town", lambda _config: None)
    else:
        searching.llm.enabled = False

    assert title(store, searching, banners("race-04", said="TRAIL"), race()) is None
    assert web.asked == []


# --- the owner's word ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("said", "expected"), [("The Oak Run", "The Oak Run · 2024"), (None, None)]
)
def test_the_owners_word_stands_over_signs_and_searches(store, searching, web, said, expected):
    pictures = race()
    immich = banners("race-00", "race-04", "race-08")
    title(store, searching, immich, pictures)
    event = events_by_picture(store, ["race-00"])["race-00"]
    span = event.starts_at, event.ends_at

    name_by_owner(store, event, said, [p.id for p in pictures], span)
    late = picture("late-banner", 45)
    immich.signs[late.id] = BANNER

    assert title(store, searching, immich, pictures, [*pictures, late]) == expected
    assert web.asked == []


def test_a_picture_the_owner_took_out_stays_out(store, config):
    immich = banners("race-00", "race-04", "race-08")
    title(store, config, immich, race())
    event = events_by_picture(store, ["race-02"])["race-02"]

    take_out(store, event.id, "race-02")
    title(store, config, immich, race())

    assert "race-02" not in events_by_picture(store, [p.id for p in race()])


def test_another_year_of_the_race_is_an_event_of_its_own(store, config):
    title(store, config, banners("race-00", "race-04", "race-08"), race())
    year_later = START + timedelta(days=364)
    pictures = [picture(f"next-{i}", i * 10, start=year_later) for i in range(6)]

    # Two banners would not be enough on their own.
    found = title(store, config, banners("next-1", "next-4", said="OAKFORD\nTRAIL 2025"), pictures)

    assert found == "Oakford Trail · 2025"
    assert len(named_events(store)) == 2


def test_a_film_with_a_day_of_no_event_keeps_todays_title(store, config):
    trip = [picture(f"trip-{i}", 1440 + i * 10, at=ELSEWHERE) for i in range(8)]

    assert title(store, config, banners("race-00", "race-04", "race-08"), [*race(), *trip]) is None


def test_the_shown_name_of_a_town_comes_before_the_librarys_own():
    """Both are in as many pictures, and a set would put either first."""
    for number in range(12):
        exif = ExifInfo(city=f"Own {number}", place_name=f"Shown {number}")
        row = make_asset("one", file_created_at=START).model_copy(update={"exif_info": exif})
        assert events._towns([row]) == (f"Shown {number}", f"Own {number}")


def test_two_places_at_one_time_are_two_events(store, config):
    title(store, config, banners("race-00", "race-04", "race-08"), race())
    span = START.replace(tzinfo=None), START.replace(tzinfo=None) + timedelta(hours=1)

    assert event_of(store, ["unknown"], span, TOWN) is not None
    assert event_of(store, ["unknown"], span, (10.0, 10.0)) is None
    assert replace(named_events(store)[0], status="question").shown is None


@pytest.mark.parametrize("configured", [False, True])
@pytest.mark.parametrize("right_day", [False, True])
def test_search_can_check_immichs_banner_without_a_title_model(
    store, config, web, monkeypatch, configured, right_day
):
    # WHY: a configured text model can be serving another feature.
    monkeypatch.setattr(events, "ask_the_reader", lambda *_: pytest.fail("reader is off"))
    config.llm.enabled, config.llm.model = configured, "a-reader"
    config.title_screens.llm_titles = False
    immich = banners("race-04")
    assert title(store, config, immich, race()) is None
    assert not web.asked

    config.network.event_search = "duckduckgo"
    if not right_day:
        web.pages = {"https://oakford.example/trail": PAGE.replace("12 May", "13 May")}
    found = title(store, config, immich, race())
    assert web.asked and all("trail" not in q.lower() for q in web.asked)
    assert found == ("Oakford Trail · 2024" if right_day else None)


def test_an_empty_model_answer_cannot_erase_the_name_on_the_banner(
    store, searching, web, monkeypatch
):
    # WHY: the model saw the search results but found nothing.
    searching.title_screens.llm_titles = True
    monkeypatch.setattr(events, "ask_the_reader", lambda *_: '{"events": []}')
    assert title(store, searching, banners("race-04"), race()) == "Oakford Trail · 2024"


@pytest.mark.parametrize("count", [1, 2])
def test_two_banners_and_the_finish_prove_a_name_without_a_lookup(store, config, web, count):
    config.network.event_search = "duckduckgo"
    config.llm.enabled = False
    web.said = "Oakford Trail 2024 | Runners club"
    ids = ("race-02", "race-07")[:count]
    captioned(store, "Runners at the finish line", *ids)
    found = title(store, config, banners(*ids, said="OAKFORD TRAIL"), race())
    assert found == ("Oakford Trail · 2024" if count == 2 else None)
    assert not web.asked


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("OAKFORD\nTRAIL", "Oakford Trail · 2024"),
        ("OAKFORD\nTRAIL\n2023", None),
        ("SPONSOR\nBANK", None),
    ],
)
def test_search_can_read_a_banner_across_lines_but_does_not_guess_from_a_sponsor(
    store, config, web, text, expected
):
    config.network.event_search = "duckduckgo"
    config.llm.enabled = False
    captioned(store, "Runners at the finish line", "race-02", "race-07")
    immich = banners("race-02", "race-07", said=text)
    assert title(store, config, immich, race()) == expected
    assert not web.asked


def test_two_festival_posters_and_the_crowd_can_name_the_day_before_search(store, config, web):
    config.network.event_search = "duckduckgo"
    config.llm.enabled = False
    web.said = "Sundial Festival"
    captioned(store, "A crowd at a festival", "race-02", "race-07")
    immich = banners("race-02", "race-07", said="SUNDIAL\nFESTIVAL")
    found = title(store, config, immich, race())
    assert not web.asked
    assert found == "Sundial Festival · 2024"
