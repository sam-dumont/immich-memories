"""A catalogue heading in another language is a translation job, not a new title."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

import pytest

from immich_memories.config.loader import Config
from immich_memories.timeperiod import DateRange
from immich_memories.titles.film_stories import FilmStories
from immich_memories.titles.film_title import resolve_film_title
from immich_memories.titles.title_source import TitleSource

TITLE = "Moving to Hillford"
SUBTITLE = "Boxes in the garden"
FRENCH = "Déménagement à Hillford"
BELOW = "Des cartons dans le jardin"


# WHY: exercise the film decision without calling a model or writing judgments.
class Reader:
    def __init__(
        self,
        title: str | None = FRENCH,
        subtitle: str = BELOW,
        *,
        back_title: str = TITLE,
        back_subtitle: str = SUBTITLE,
    ) -> None:
        self.answer: str | Exception = json.dumps({"title": title, "subtitle": subtitle})
        self.prompts: list[str] = []
        self.back: str | Exception = json.dumps({"title": back_title, "subtitle": back_subtitle})

    def ask(self, stage: str, prompt: str, max_tokens: int = 260, **kwargs: Any) -> str:
        self.prompts.append(prompt)
        answer = self.answer if len(self.prompts) == 1 else self.back
        if isinstance(answer, Exception):
            raise answer
        return answer


def _card(reader: Reader, **options: Any):
    day = datetime(2025, 6, 24)
    config = Config(title_screens={"locale": "fr", "llm_titles": True})
    if options.pop("has_model", True):
        config.llm = config.llm.model_copy(update={"enabled": True, "model": "reader"})
    row = {"day": day.date(), "title": TITLE, "subtitle": SUBTITLE, "title_locale": "en"}
    row.update(options.pop("row", {}))
    return resolve_film_title(
        enabled=options.pop("enabled", None),
        title_override=options.pop("title_override", row["title"]),
        subtitle_override=options.pop("subtitle_override", row["subtitle"]),
        config=config,
        clips=[],
        person_names=[],
        memory_type="special_day",
        date_range=DateRange(start=day, end=day.replace(hour=23)),
        memory_preset_params=row,
        # WHY: a failed translation may ask the general title model.
        ask=options.pop("ask", lambda **_: None),
        subtitle_reader=lambda: reader,
        **options,
    )


def test_the_film_translates_both_lines_of_the_catalogue_card() -> None:
    reader = Reader()
    assert _card(reader) == (FRENCH, BELOW, TitleSource.MODEL)
    prompt, check = reader.prompts
    assert TITLE in prompt and SUBTITLE in prompt and "French" in prompt
    assert FRENCH in check and BELOW in check and "English" in check
    assert TITLE not in check and SUBTITLE not in check


def test_private_catalogue_text_never_reaches_either_model() -> None:
    reader = Reader()

    def general(**_: Any) -> None:
        pytest.fail("The free-form prompt would include the private catalogue text")

    assert _card(reader, privacy_mode=True, ask=general) == (
        "24 juin 2025",
        None,
        TitleSource.FALLBACK,
    )
    assert not reader.prompts


@pytest.mark.parametrize("title", ["Déménagement à Woodlake", "Déménagement à Hillford en 2025"])
def test_a_translation_cannot_invent_a_place_or_year(title: str) -> None:
    assert _card(Reader(title=title)) == ("24 juin 2025", None, TitleSource.FALLBACK)


@pytest.mark.parametrize("title", ["24 June 2025", "2025-06-24", "2025"])
def test_a_date_only_record_is_not_an_occasion_to_translate(title: str) -> None:
    reader = Reader()
    assert _card(reader, row={"title": title, "subtitle": None}) == (
        "24 juin 2025",
        None,
        TitleSource.FALLBACK,
    )
    assert not reader.prompts


def test_translation_cannot_turn_a_heading_into_a_broken_list() -> None:
    reader = Reader("Hillford et 2025")
    assert _card(reader, row={"title": "Moving to Hillford, 2025"}) == (
        "24 juin 2025",
        None,
        TitleSource.FALLBACK,
    )


def test_the_town_alone_cannot_replace_the_reason_for_a_film() -> None:
    reader = Reader("Hillford")
    assert _card(reader, stories=FilmStories(places=("Hillford",))) == (
        "24 juin 2025",
        None,
        TitleSource.FALLBACK,
    )


@pytest.mark.parametrize(
    "line", [SUBTITLE, "La visite de Pat", "Déménagement à Hillford", "Des cartons pour 3", "!"]
)
def test_an_unusable_second_line_does_not_cost_the_translation_its_title(line: str) -> None:
    assert _card(Reader(subtitle=line)) == (FRENCH, None, TitleSource.MODEL)


def test_a_subtitle_cannot_echo_the_heading_even_if_both_name_the_same_place() -> None:
    assert _card(Reader(subtitle=FRENCH), row={"subtitle": "The garden in Hillford"}) == (
        FRENCH,
        None,
        TitleSource.MODEL,
    )


@pytest.mark.parametrize("options", [{"enabled": False}, {"has_model": False}])
def test_model_off_keeps_the_localised_day_without_asking(options: dict) -> None:
    reader = Reader()
    assert _card(reader, **options) == ("24 juin 2025", None, TitleSource.FALLBACK)
    assert not reader.prompts


def test_a_typed_heading_or_a_confirmed_event_has_priority() -> None:
    reader = Reader()
    assert _card(reader, title_override="Original", subtitle_override="Owner's words") == (
        "Original",
        "Owner's words",
        TitleSource.OVERRIDE,
    )
    assert _card(reader, event=lambda: "Festival") == ("Festival", None, TitleSource.EVENT)
    assert not reader.prompts


def test_a_typed_subtitle_stays_exactly_as_written_and_out_of_the_prompt() -> None:
    reader = Reader()
    assert _card(reader, subtitle_override="Owner's words") == (
        FRENCH,
        "Owner's words",
        TitleSource.MODEL,
    )
    assert all("Owner's words" not in prompt for prompt in reader.prompts)


def test_an_existing_card_in_the_target_language_is_not_rewritten() -> None:
    reader = Reader()
    assert _card(reader, row={"title_locale": "fr", "title": FRENCH, "subtitle": BELOW}) == (
        FRENCH,
        BELOW,
        TitleSource.OCCASION,
    )
    assert not reader.prompts


@pytest.mark.parametrize(
    "answer", [TimeoutError(), "invalid", '{"title": 4}', '{"title": "Moving to Hillford"}']
)
def test_unavailable_or_untranslated_answers_leave_the_local_fallback(
    answer: str | Exception,
) -> None:
    reader = Reader()
    reader.answer = answer
    assert _card(reader) == ("24 juin 2025", None, TitleSource.FALLBACK)


@pytest.mark.parametrize("title", ["Déménagement", "Déménagement à Millford"])
def test_a_known_destination_must_survive_translation(title: str) -> None:
    assert _card(Reader(title), stories=FilmStories(places=("Hillford",))) == (
        "24 juin 2025",
        None,
        TitleSource.FALLBACK,
    )


def test_a_multiword_place_does_not_make_an_article_a_proper_name() -> None:
    reader = Reader("Le déménagement à Hillford")
    assert _card(reader, stories=FilmStories(places=("Hillford", "Le Rivage"))) == (
        "Le déménagement à Hillford",
        BELOW,
        TitleSource.MODEL,
    )
    assert all("Le Rivage" not in prompt for prompt in reader.prompts)


def test_translation_cannot_assert_a_relationship_the_catalogue_never_named() -> None:
    assert _card(Reader(subtitle="Avec les cousins")) == (FRENCH, None, TitleSource.MODEL)
    reader = Reader(subtitle="Avec les cousins", back_subtitle="With the cousins")
    assert _card(reader, row={"subtitle": "With the cousins"}) == (
        FRENCH,
        "Avec les cousins",
        TitleSource.MODEL,
    )


def test_a_translation_preserves_the_spelling_of_the_place_in_the_catalogue():
    result = _card(
        Reader(title="Déménagement à hillford"), stories=FilmStories(places=("Hillford",))
    )
    assert result[0] == FRENCH


@pytest.mark.parametrize(
    ("source", "translated", "back"),
    [
        ("Market walk", "Victoire au championnat du monde", "World championship victory"),
        ("Lunch by the lake", "Mariage au bord du lac", "Wedding by the lake"),
        ("Market walk", "Promenade au marché de paris", "Market walk in paris"),
        ("Market walk", "Promenade au marché avec marie", "Market walk with marie"),
    ],
)
def test_a_translation_cannot_add_an_occasion_place_or_person_in_lower_case(
    source: str, translated: str, back: str
) -> None:
    reader = Reader(translated, "", back_title=back, back_subtitle="")
    assert _card(reader, row={"title": source, "subtitle": ""}) == (
        "24 juin 2025",
        None,
        TitleSource.FALLBACK,
    )


def test_an_invented_subtitle_does_not_cost_an_accurate_title() -> None:
    reader = Reader(
        subtitle="Mariage au bord du lac",
        back_title="moving to hillford!",
        back_subtitle="Wedding by the lake",
    )
    assert _card(reader, row={"subtitle": "Lunch by the lake"}) == (FRENCH, None, TitleSource.MODEL)


@pytest.mark.parametrize("answer", [TimeoutError(), "invalid", '{"title": 4}', "{}"])
def test_the_card_falls_back_if_it_cannot_check_the_translation(answer: str | Exception) -> None:
    reader = Reader()
    reader.back = answer
    assert _card(reader) == ("24 juin 2025", None, TitleSource.FALLBACK)
