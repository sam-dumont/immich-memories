"""Review the same cut with its original title candidates, no new prose."""

from __future__ import annotations

import json
from datetime import datetime
from types import SimpleNamespace
from typing import Any

import pytest

from immich_memories.config.loader import Config
from immich_memories.processing.render_inputs import CutTitles
from immich_memories.timeperiod import DateRange
from immich_memories.titles.film_stories import FilmStories, FilmStory, film_stories_from_plan
from immich_memories.titles.film_title import resolve_film_title
from immich_memories.titles.title_source import TitleSource

SPAN = DateRange(datetime(2025, 6, 24), datetime(2025, 7, 5))
TRIP = {
    "location_name": "Hillford and Lakeview",
    "trip_start": SPAN.start.date(),
    "trip_end": SPAN.end.date(),
}
HEADING = "Through Hillford and Lakeview · 2025"
ROUTE = "From the old docks to the hills"


def _card(kind: str, **kwargs: Any):
    config = Config(title_screens={"locale": kwargs.pop("locale", "en"), "llm_titles": True})
    config.llm = config.llm.model_copy(update={"enabled": True, "model": "reader"})
    return resolve_film_title(
        enabled=kwargs.pop("enabled", True),
        title_override=kwargs.pop("title_override", None),
        clips=kwargs.pop("clips", []),
        config=config,
        memory_type=kind,
        date_range=SPAN,
        person_names=[],
        memory_preset_params=kwargs.pop("params", TRIP if kind == "trip" else {}),
        # WHY: no actual model may be contacted in a synthetic review.
        ask=lambda **_: pytest.fail("A free-form model answer is not a title candidate"),
        **kwargs,
    )


@pytest.mark.parametrize("enabled", [False, True])
def test_review_keeps_the_saved_trip_heading_and_route(enabled: bool) -> None:
    saved = CutTitles(HEADING, ROUTE, "model", TRIP)
    assert _card("trip", saved_card=saved, enabled=enabled) == (HEADING, ROUTE, TitleSource.MODEL)


def test_opt_in_does_not_authorise_making_up_a_new_heading_or_line() -> None:
    def reader():
        pytest.fail("A period summary cannot license a new subtitle")

    assert _card("special_day") == ("24 June 2025", None, TitleSource.FALLBACK)
    assert _card("trip")[2] == TitleSource.PLACE
    assert (
        _card(
            "season",
            params={"season": "summer"},
            stories=FilmStories(thesis="Swimming"),
            subtitle_reader=reader,
        )[1]
        is None
    )


@pytest.mark.parametrize("source", ["event", "model", None, "unknown"])
def test_a_current_event_replaces_the_suggested_heading(source: str | None) -> None:
    saved = CutTitles("Old heading", "A caption", source, {})
    assert _card("special_day", saved_card=saved, event=lambda: "Confirmed Fair") == (
        "Confirmed Fair",
        None,
        TitleSource.EVENT,
    )


def test_a_saved_owner_edit_is_not_an_event_guess() -> None:
    saved = CutTitles("My edit", "My caption", "override", {})
    assert _card("special_day", saved_card=saved, event=lambda: "Fair") == (
        "My edit",
        "My caption",
        TitleSource.OVERRIDE,
    )
    assert _card(
        "special_day", saved_card=saved, title_override="Latest edit", event=lambda: "Fair"
    ) == ("Latest edit", None, TitleSource.OVERRIDE)
    assert _card(
        "trip", saved_card=CutTitles(HEADING, ROUTE, "model", TRIP), subtitle_override="Notes"
    ) == (HEADING, "Notes", TitleSource.MODEL)


@pytest.mark.parametrize(
    "saved",
    [
        CutTitles(HEADING, ROUTE, None, TRIP),
        CutTitles(HEADING, ROUTE, "model", TRIP | {"location_name": "Elsewhere"}),
        CutTitles(HEADING, ROUTE, "model", TRIP | {"trip_start": SPAN.end.date()}),
        CutTitles("Unrelated town", ROUTE, "model", TRIP),
        CutTitles("Family time in Hillford", None, "model", TRIP),
        CutTitles("Hillford · 2022", None, "model", TRIP),
    ],
)
def test_a_stale_or_generic_heading_cannot_displace_the_current_trip(saved: CutTitles) -> None:
    assert _card("trip", saved_card=saved) == _card("trip")


def test_a_private_review_cannot_reuse_a_public_heading() -> None:
    saved = CutTitles(HEADING, ROUTE, "model", TRIP)
    assert _card("trip", saved_card=saved, privacy_mode=True) == _card("trip", privacy_mode=True)


def test_a_trip_subtitle_can_span_the_route_but_cannot_single_out_one_episode() -> None:
    stories = FilmStories(
        stories=(
            FilmStory("Lunch at the old docks", "major"),
            FilmStory("The train ride", "major"),
            FilmStory("Evening in the hills", "major"),
        )
    )
    for caption, expected in ((ROUTE, ROUTE), ("Lunch at the docks", None), ("Family time", None)):
        saved = CutTitles(HEADING, caption, "model", TRIP)
        assert _card("trip", saved_card=saved, stories=stories) == (
            HEADING,
            expected,
            TitleSource.MODEL,
        )


# WHY: the translator's structured reply is the only external input.
class Translator:
    def __init__(self, title: str, subtitle: str):
        self.answer = json.dumps({"title": title, "subtitle": subtitle})

    def ask(self, stage: str, prompt: str, **kwargs: Any) -> str:
        return self.answer


@pytest.mark.parametrize(
    "heading", ["A moment in the garden", "Family time at home", "Action on the water"]
)
def test_a_stock_phrase_cannot_pass_as_a_translation(heading: str) -> None:
    params = {"title": "Le déménagement", "subtitle": "La dernière caisse", "title_locale": "fr"}
    assert _card(
        "special_day",
        params=params,
        title_override=params["title"],
        subtitle_reader=lambda: Translator(heading, "The thrill of the day"),
    ) == ("24 June 2025", None, TitleSource.FALLBACK)


def test_rejecting_a_stock_subtitle_preserves_a_good_translation() -> None:
    params = {"title": "Le déménagement", "subtitle": "La dernière caisse", "title_locale": "fr"}
    assert _card(
        "special_day",
        params=params,
        title_override=params["title"],
        subtitle_reader=lambda: Translator("Moving house", "Time in the garden"),
    ) == ("Moving house", None, TitleSource.MODEL)


def _place_card(title, cities, *, places=("Hillford",), resolved=None, **kwargs):
    day = SPAN.start.date()
    row = {"day": day}
    clips = [
        SimpleNamespace(
            asset=SimpleNamespace(
                exif_info=SimpleNamespace(city=city, place_name=resolved[i] if resolved else None)
            )
        )
        for i, city in enumerate(cities)
    ]
    return _card(
        "special_day",
        params=row,
        clips=clips,
        stories=kwargs.pop("stories", FilmStories(places=places)),
        saved_card=CutTitles(title, "Stale", "model", row),
        **kwargs,
    )


@pytest.mark.parametrize("when", ["24 June 2025", "June 2025", "2025"])
def test_a_whole_day_in_one_confirmed_place_keeps_its_plain_saved_heading(when):
    title = f"Hillford, {when}"
    assert _place_card(title, ["Hillford", None]) == (title, None, TitleSource.MODEL)
    assert _place_card(title, ["Hillford"], event=lambda: "Fair")[0] == "Fair"


@pytest.mark.parametrize(
    ("title", "cities", "places"),
    [
        ("Hillford, 2025", ["Hillford", "Hillford", "Lakeview"], ("Hillford",)),
        ("Hillford, 2025", ["Hillford"], ("Hillford", "Lakeview")),
        ("Hillford, 2024", ["Hillford"], ("Hillford",)),
        ("Hillford, May 2025", ["Hillford"], ("Hillford",)),
        ("Hillford, Kit and 2025", ["Hillford"], ("Hillford",)),
        ("Kit, 2025", ["Hillford"], ("Hillford",)),
    ],
)
def test_a_rejected_saved_heading_still_gets_the_place_and_date(title, cities, places):
    assert _place_card(title, cities, places=places) == (
        "Hillford, 24 June 2025",
        None,
        TitleSource.PLACE,
    )


def test_keep_the_immich_town_even_when_the_geocoder_disagrees():
    cities = ["Hillford", "Hillford"]
    for resolved in (["Hillbay", "Hillbay"], ["Hillbay", "Brook"]):
        assert _place_card("Hillford, 2025", cities, resolved=resolved)[0] == "Hillford, 2025"


def test_a_missing_town_falls_back_to_the_geocoder_then_the_day():
    assert _place_card("", [None], resolved=["Hillbay"])[0] == "Hillbay, 24 June 2025"
    assert _place_card("Hillford, 2025", [None], places=())[0] == "24 June 2025"
    assert _place_card("Hillford, 2025", ["Hillford"], privacy_mode=True)[0] == "24 June 2025"


def test_a_named_stop_in_the_cut_outranks_the_most_photographed_town():
    towns = ["Hillford", "Hillford", "Lakeview"]
    assert _place_card("Kit and Pat in Lakeview", towns, places=("Lakeview", "Hillford")) == (
        "Lakeview, 24 June 2025",
        None,
        TitleSource.PLACE,
    )
    assert (
        _place_card("Kit and Pat in Elsewhere", towns, places=("Elsewhere", "Hillford"))[0]
        == "Hillford, 24 June 2025"
    )
    assert (
        _place_card("Lakeview, Hillford 2025", towns, places=("Lakeview", "Hillford"))[0]
        == "Lakeview, Hillford 2025"
    )


@pytest.mark.parametrize(
    ("title", "language", "keep"),
    [
        ("The storm in Hillford", "en", True),
        ("The storm in Hillford", "nl", False),
        ("A moment in Hillford", "en", False),
        ("The parade in Hillford", "en", False),
        ("Kit and Pat in Hillford", "en", False),
        ("The storm in Hillford, 2024", "en", False),
    ],
)
def test_a_saved_subject_needs_the_day_its_place_and_the_summary(title, language, keep):
    story = {
        "thesis": "Kit and Pat wait outside on a stormy afternoon.",
        "thesis_locale": language,
        "episodes": [
            {
                "title": "Hillford",
                "weight": "major",
                "people": ["Kit", "Pat"],
                "places": ["Hillford", "Lakeview"],
            }
        ],
    }
    result = _place_card(
        title,
        ["Lakeview", "Hillford", "Hillford"],
        stories=film_stories_from_plan({"story": story}),
        enabled=False,
    )
    if keep:
        assert result == (title, None, TitleSource.MODEL)
    else:
        assert result == ("Hillford, 24 June 2025", None, TitleSource.PLACE)


def test_a_catalogue_date_can_gain_a_town_but_a_typed_date_stands():
    row = {"day": SPAN.start.date(), "title": "24 June 2025"}
    clips = [SimpleNamespace(asset=SimpleNamespace(exif_info=SimpleNamespace(city="Hillford")))]
    assert _card("special_day", params=row, title_override=row["title"], clips=clips)[0] == (
        "Hillford, 24 June 2025"
    )
    assert _card("special_day", title_override=row["title"], clips=clips)[0] == "24 June 2025"


def test_a_saved_pair_must_match_both_the_pictures_and_the_year():
    towns = ["Portoverde", "San Nube"]
    assert _place_card("Portoverde, San Nube 2025", towns)[0] == "Portoverde, San Nube 2025"
    assert _place_card("Portoverde, San Nube 2024", towns)[0] == "Portoverde, 24 June 2025"
    assert _place_card("Portoverde, Elsewhere 2025", towns)[0] == "Portoverde, 24 June 2025"


def test_more_photos_at_the_next_stop_do_not_rename_the_day():
    towns = ["Portoverde", "San Nube", "San Nube"]
    assert _place_card("", towns)[0] == "Portoverde, 24 June 2025"


@pytest.mark.parametrize(
    "city,resolved,locale,expected",
    [
        ("Vienna", "Hillford", "fr", "Vienne"),
        ("London", None, "it", "Londra"),
        ("Wien", None, "en", "Vienna"),
        ("Hillford", "Vienne", "fr", "Hillford"),
    ],
)
def test_a_day_uses_the_same_town_in_the_films_language(city, resolved, locale, expected):
    card = _place_card("", [city], resolved=[resolved], locale=locale, enabled=False)
    assert card[0].startswith(f"{expected}, ")


def test_an_outing_keeps_its_village_and_localises_the_finish():
    def outing(city, resolved):
        asset = SimpleNamespace(
            exif_info=SimpleNamespace(city=city, place_name=resolved), local_taken_at=SPAN.start
        )
        return _card(
            "special_day",
            clips=[SimpleNamespace(asset=asset)],
            params={
                "day": SPAN.start.date(),
                "occasion": {"kind": "outing"},
                "outing_activity": "run",
            },
            locale="fr",
            enabled=False,
        )[0]

    assert "Vienne" in outing("Vienna", None)
    assert "Hillford" in outing("Hillford", "Vienne")


def test_a_city_elsewhere_can_share_a_name_with_a_capital():
    for country, expected in [("Canada", "London"), ("United Kingdom", "Londres")]:
        exif = SimpleNamespace(city="London", country=country, place_name=None)
        asset = SimpleNamespace(exif_info=exif, local_taken_at=SPAN.start)
        for occasion in ({}, {"kind": "outing"}):
            result = _card(
                "special_day",
                clips=[SimpleNamespace(asset=asset)],
                params={"day": SPAN.start.date(), "occasion": occasion},
                locale="fr",
                enabled=False,
            )
            assert expected in result[0]
