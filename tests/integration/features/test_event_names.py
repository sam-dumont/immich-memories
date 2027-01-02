"""A film of a race carries the race's name, from the signs in its pictures to the finished file.

`generate` runs the real Basic editor over a day of the fixture library whose pictures carry the
signs of a race that never was. The second film of each test has nobody left to ask.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest
import yaml

from tests.e2e.fake_immich import FakeImmichServer
from tests.e2e.fake_library import ALL_PICTURES
from tests.features.cli_harness import UserHome, films_under
from tests.integration.features.event_web import EventWeb, event_web
from tests.integration.features.real_editor import EditedFilm, generate, home_on, run
from tests.integration.features.served_ui import free_port, serve_ui

pytestmark = [pytest.mark.integration, pytest.mark.fake_immich_only("puts signs on pictures")]

DAY = "2025-07-28"
RACE = "Ålesund Night Trail"
TITLE = f"{RACE} · 2025"
_OF_THE_DAY = sorted(
    (p for p in ALL_PICTURES if p.day == DAY and p.place is not None and not p.is_video),
    key=lambda p: p.taken_at,
)
# WHY a named style: "auto" draws one of five by lot for every render, so two films of one title
# would differ in their letters, and a title that didn't change would look as if it had.
_ONE_STYLE = {"IMMICH_MEMORIES_TITLE_SCREENS__STYLE_MODE": "modern_warm"}
# Four pictures across the afternoon.
_WITH_SIGNS = [p.asset_id for p in _OF_THE_DAY[:: len(_OF_THE_DAY) // 4]][:4]
_PAGE = f"{RACE}, 28 July 2025, start at the harbour of Ålesund"

# The real editor, with the search site and the pages it finds on the test's own server.
_ASKING = """
import sys
from functools import partial

import immich_memories.analysis.events.film as events
import immich_memories.analysis.places.geocoder as place_geocoder
import immich_memories.config.tiers as config_tiers

config_tiers.TIERS["basic"][config_tiers._PREPARATION] = "metadata_only"
place_geocoder.nominatim_fetch = lambda *_args, **_kwargs: lambda *_point: None
# WHY: the search site and its pages are the internet; a page is otherwise read only from a
# public address, and this server is not one.
events.DuckDuckGo = partial(events.DuckDuckGo, url="{url}/html/")
events.read_page = partial(events.read_page, allowed=lambda url: url.startswith("{url}/"))
from immich_memories.cli import main

sys.argv = ["immich-memories", *sys.argv[1:]]
main()
"""


@contextmanager
def _library(
    root: Path, shared: FakeImmichServer, signs: dict[str, str]
) -> Iterator[FakeImmichServer]:
    server = FakeImmichServer.start(root, media_of=shared, signs=signs)
    try:
        yield server
    finally:
        server.close()
    assert server.refused == [], server.refused


def _film(
    home: UserHome, days: tuple[str, str] = (DAY, DAY), child: str | None = None
) -> EditedFilm:
    runner = (lambda *a: run(*a, child=child)) if child else run
    window = ("--start", days[0], "--end", days[1])
    options = ("--include-photos", "--no-music", "--quiet")
    return generate(home, *window, *options, runner=runner)


def _title_only(home: UserHome, web: EventWeb, lookup_seconds: float = 60.0) -> str | None:
    """The title of a cut that is planned and not rendered."""
    window = ("--start", DAY, "--end", DAY)
    options = ("--include-photos", "--no-music", "--quiet", "--no-render")
    shorter = f"events._LOOKUP_SECONDS = {lookup_seconds}\nsys.argv ="
    child = _ASKING.replace("{url}", web.url).replace("sys.argv =", shorter)
    result = run(home, "generate", *window, *options, child=child)
    assert result.returncode == 0, result.explain()
    return _newest_title(home)


def _newest_title(home: UserHome) -> str | None:
    records = (home.root / ".immich-memories").rglob("cut-titles.private.json")
    kept = max(records, key=lambda path: path.stat().st_mtime, default=None)
    return json.loads(kept.read_text())["title"] if kept else None


def _title(film: EditedFilm) -> str | None:
    kept = Path(film.plan["__attempt_dir__"]) / "cut-titles.private.json"
    return json.loads(kept.read_text())["title"] if kept.exists() else None


def _white(film: Path, at: float, crop: str) -> float:
    """The share of a cropped frame as bright as lettering."""
    frame = subprocess.run(  # noqa: S603 -- fixed ffmpeg argv
        ["ffmpeg", "-v", "error", "-ss", f"{at}", "-i", str(film), "-frames:v", "1"]
        + ["-vf", f"crop={crop},format=gray", "-f", "rawvideo", "-"],
        capture_output=True,
        check=True,
    ).stdout
    assert frame, f"no frame at {at}s"
    return sum(value > 200 for value in frame) / len(frame)


def _title_frame(film: Path) -> str:
    """The opening title's lettering as a coarse grid of light and dark."""
    frame = subprocess.run(  # noqa: S603 -- fixed ffmpeg argv
        ["ffmpeg", "-v", "error", "-ss", "1.5", "-i", str(film), "-frames:v", "1"]
        + ["-vf", "scale=160:90:flags=area,format=gray", "-f", "rawvideo", "-"],
        capture_output=True,
        check=True,
    ).stdout
    assert frame, "no title frame"
    return "".join("#" if value > 170 else "." for value in frame)


def _letters_apart(film: Path, other: Path) -> float:
    """The share of the opening title that is light in one film and dark in the other."""
    pairs = list(zip(_title_frame(film), _title_frame(other), strict=True))
    return sum(one != two for one, two in pairs) / len(pairs)


def _letters_past_the_town(film: Path, at: float) -> float:
    """How much lettering stands where "Ålesund Night Trail" ends and "Ålesund, Norway" doesn't
    reach: sharp steps between neighbouring pixels, since a sky is as bright as the letters."""
    wide = 40
    frame = subprocess.run(  # noqa: S603 -- fixed ffmpeg argv
        ["ffmpeg", "-v", "error", "-ss", f"{at}", "-i", str(film), "-frames:v", "1"]
        + ["-vf", f"scale=1280:720,crop={wide}:36:348:40,format=gray", "-f", "rawvideo", "-"],
        capture_output=True,
        check=True,
    ).stdout
    assert frame, f"no frame at {at}s"
    steps = (abs(frame[i] - frame[i - 1]) for i in range(1, len(frame)) if i % wide)
    return sum(step > 25 for step in steps) / len(frame)


@pytest.mark.feature("titles.event-name")
def test_a_race_is_named_from_its_signs_and_a_later_film_captions_a_picture_without_one(
    tmp_path: Path, fake_immich: FakeImmichServer, outbound_trap
):
    signs = dict.fromkeys(_WITH_SIGNS, "ÅLESUND\nNIGHT TRAIL 2025")
    with _library(tmp_path / "signs", fake_immich, signs) as immich:
        home = home_on(tmp_path / "home", immich, outbound_trap.env())
        film = _film(home)

    assert _title(film) == TITLE
    assert _white(film.film, 1.5, "iw*4/5:ih/12:iw/10:ih*13/30") > 0.05

    # The signs are gone from this Immich; what they said is in the store.
    with _library(tmp_path / "plain", fake_immich, {}) as immich:
        home.write_config(_pointed_at(home, immich))
        days = _film(home, days=("2025-07-26", "2025-07-30"))

    assert _title(days) != TITLE
    of_the_race = [
        (shot, row["asset_id"])
        for shot, row in zip(days.shots, days.carriers, strict=True)
        if row["taken"].startswith(DAY)
    ]
    assert of_the_race
    assert not {asset_id for _shot, asset_id in of_the_race} & set(_WITH_SIGNS)
    first = of_the_race[0][0]
    assert _letters_past_the_town(days.film, first.middle) > 0.03


def _pointed_at(home: UserHome, immich: FakeImmichServer) -> dict:
    config = yaml.safe_load(home.config_path.read_text())
    config["immich"]["url"] = immich.base_url
    config["immich"]["api_key"] = immich.api_key
    return config


@pytest.mark.feature("titles.event-name")
def test_a_name_corrected_in_the_web_app_is_the_next_render_s_title(
    tmp_path: Path, fake_immich: FakeImmichServer, outbound_trap
):
    signs = dict.fromkeys(_WITH_SIGNS, "ÅLESUND\nNIGHT TRAIL 2025")
    with _library(tmp_path / "signs", fake_immich, signs) as immich:
        home = home_on(tmp_path / "home", immich, outbound_trap.env() | _ONE_STYLE)
        home.turn_sign_in_off()
        film = _film(home)
        port = free_port()
        url = f"http://127.0.0.1:{port}/api/v1/runs/{film.run_id}/event"
        with serve_ui(home, "ui", "--port", str(port), port=port):
            found = httpx.get(url, timeout=30).json()
            changed = httpx.post(url, json={"name": "Harbour Lights Run"}, timeout=30)
        assert found["name"] == RACE
        assert changed.status_code == 200, changed.text
        corrected = run(home, "runs", "render", film.run_id)
        assert corrected.returncode == 0, corrected.explain()
        rendered = max(films_under(home.videos), key=lambda path: path.stat().st_mtime)
        renamed = _letters_apart(rendered, film.film)
        assert renamed > 0.005
        # A later film reads the same signs, and the person's name still wins.
        later = _film(home)

    assert _title(later) == "Harbour Lights Run · 2025"
    # The same words, but for what encoding them twice makes of their edges.
    assert _letters_apart(later.film, rendered) < renamed / 5


@pytest.fixture
def web() -> Iterator[EventWeb]:
    with event_web(RACE, _PAGE) as site:
        yield site


@pytest.fixture
def one_sign(tmp_path: Path, fake_immich: FakeImmichServer) -> Iterator[FakeImmichServer]:
    """One readable word in the whole day: the kind of event, and no name."""
    with _library(tmp_path / "signs", fake_immich, {_WITH_SIGNS[1]: "TRAIL"}) as immich:
        yield immich


def _searching_home(tmp_path: Path, immich: FakeImmichServer, web: EventWeb) -> UserHome:
    # No outbound trap: the config names no host but the fake Immich and this test's server.
    home = home_on(tmp_path / "home", immich, {})
    config = yaml.safe_load(home.config_path.read_text())
    config["network"] = {"event_search": "duckduckgo"}
    config.setdefault("title_screens", {})["llm_titles"] = True
    config["llm"] = {
        "enabled": True,
        "provider": "openai-compatible",
        "base_url": f"{web.url}/v1",
        "model": "a-reader",
    }
    home.write_config(config)
    return home


@pytest.mark.feature("titles.event-name")
def test_a_name_is_searched_once_and_the_next_film_needs_no_network(
    tmp_path: Path, one_sign: FakeImmichServer, web: EventWeb, outbound_trap
):
    home = _searching_home(tmp_path, one_sign, web)
    film = _film(home, child=_ASKING.replace("{url}", web.url))

    assert _title(film) == TITLE
    assert 1 <= len(web.questions) <= 3
    assert "Ålesund" in web.questions[0]
    asked = len(web.questions)

    # Every request that is not for the fake Immich now fails, and is counted.
    # Other films on this worker may have asked for a map before.
    asked_before = list(outbound_trap.requests)
    cut_off = UserHome(home.root, extra_env=tuple(outbound_trap.env().items()))
    again = _film(cut_off, child=_ASKING.replace("{url}", web.url))

    assert _title(again) == TITLE
    assert _white(again.film, 1.5, "iw*4/5:ih/12:iw/10:ih*13/30") > 0.05
    assert len(web.questions) == asked
    assert outbound_trap.requests == asked_before


@pytest.mark.feature("titles.event-name")
def test_two_places_on_a_start_sign_are_looked_up_and_name_the_film(
    tmp_path: Path, fake_immich: FakeImmichServer
):
    ride = "Bergen-Ålesund Classic"
    signs = dict.fromkeys(_WITH_SIGNS[:2], "BERGEN ÅLESUND")
    page = f"{ride}, 28 July 2025, finish at the harbour of Ålesund"
    # WHY: captions come from a vision model, which a hermetic run doesn't have.
    captions = dict.fromkeys(signs, "Riders at the start line")
    said = f"events.captions_of = lambda *_: {captions!r}\nsys.argv ="
    with _library(tmp_path / "signs", fake_immich, signs) as immich, event_web(ride, page) as web:
        home = _searching_home(tmp_path, immich, web)
        film = _film(home, child=_ASKING.replace("{url}", web.url).replace("sys.argv =", said))

    assert _title(film) == f"{ride} · 2025"
    assert "Bergen Ålesund" in web.questions[0]
    assert _white(film.film, 1.5, "iw*4/5:ih/12:iw/10:ih*13/30") > 0.05


@pytest.mark.parametrize("answer", ["refuses", "slow", "trickles"])
def test_a_search_without_an_answer_costs_the_film_its_name_and_nothing_else(
    tmp_path: Path, one_sign: FakeImmichServer, web: EventWeb, answer: str
):
    web.search = answer
    home = _searching_home(tmp_path, one_sign, web)

    assert _title_only(home, web, lookup_seconds=12.0) != TITLE
    report = run(home, "report")
    assert "The event search gave this film no answer" in report.stdout, report.explain()
    assert _title_only(home, web) != TITLE
    # The pause outlives the process: the second film asks nothing.
    assert len(web.questions) == 1


def test_with_the_search_off_one_clear_banner_names_no_film_and_asks_nobody(
    tmp_path: Path, fake_immich: FakeImmichServer, web: EventWeb
):
    banner = {_WITH_SIGNS[1]: "ÅLESUND\nNIGHT TRAIL 2025"}
    with _library(tmp_path / "signs", fake_immich, banner) as immich:
        home = _searching_home(tmp_path, immich, web)
        config = yaml.safe_load(home.config_path.read_text())
        del config["network"]
        home.write_config(config)

        assert _title_only(home, web) != TITLE
    assert web.questions == []
