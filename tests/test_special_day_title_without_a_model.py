"""A special day with no title of its own is its holiday or its date, never its month.

A day kept with an English title was shown in a French film as "Décembre 2021": the title was
set aside for the model to reword, model titles are off by default, and the template named the
month. Every surface that titles the film is checked: the cut, the card, the Immich
description and notification, and a render of a cut that kept no title.
"""

from __future__ import annotations

from datetime import date, datetime

import pytest

from immich_memories import home_country
from immich_memories.config.loader import Config
from immich_memories.i18n import SUPPORTED_LOCALES, get_month_name
from immich_memories.timeperiod import DateRange
from immich_memories.titles.film_stories import FilmStories
from immich_memories.titles.film_title import resolve_film_title, special_day_title, template_title
from immich_memories.titles.title_suggestion import TitleSuggestion
from tests.test_catalogue_translation import Reader

_CHRISTMAS = date(2021, 12, 25)
_PLAIN = date(2021, 6, 24)
_ASSUMPTION = date(2021, 8, 15)

_AT_CHRISTMAS = {
    "en": "Christmas · 2021",
    "fr": "Noël · 2021",
    "nl": "Kerstmis · 2021",
    "de": "Weihnachten · 2021",
    "es": "Navidad · 2021",
    "it": "Natale · 2021",
    "pt-BR": "Natal · 2021",
    "pt-PT": "Natal · 2021",
    "pl": "Boże Narodzenie · 2021",
    "cs": "Vánoce · 2021",
    "sv": "Juldagen · 2021",
    "ru": "Рождество · 2021",
    "ja": "クリスマス · 2021",
    "zh-Hans": "圣诞节 · 2021",
    "ko": "크리스마스 · 2021",
}
_ON_A_PLAIN_DAY = {
    "en": "24 June 2021",
    "fr": "24 juin 2021",
    "nl": "24 juni 2021",
    "de": "24. Juni 2021",
    "es": "24 de junio de 2021",
    "it": "24 giugno 2021",
    "pt-BR": "24 de junho de 2021",
    "pt-PT": "24 de junho de 2021",
    "pl": "24 czerwca 2021",
    "cs": "24. června 2021",
    "sv": "24 juni 2021",
    "ru": "24 июня 2021 г.",
    "ja": "2021年6月24日",
    "zh-Hans": "2021年6月24日",
    "ko": "2021년 6월 24일",
}


@pytest.fixture
def at_home_in(monkeypatch):
    def place(country: str | None) -> None:
        # WHY: Immich's geodata says which country the home base is in; the calendar is real.
        monkeypatch.setattr(
            "immich_memories.memory_types.holiday_params.known_home_country",
            lambda _config: country,
        )

    return place


def _config(locale: str, *, model: bool = False) -> Config:
    config = Config(title_screens={"locale": locale, "llm_titles": model})
    if model:
        config.llm = config.llm.model_copy(update={"enabled": True, "model": "a-reader"})
    return config


def _span(day: date) -> DateRange:
    return DateRange(start=datetime(day.year, day.month, day.day, 9), end=datetime(
        day.year, day.month, day.day, 23, 30))  # fmt: skip


def _row(day: date, title: str = "A family day at home", **more) -> dict:
    return {"day": day, "title": title, "subtitle": "", "title_locale": "en", **more}


def _titled(
    day: date,
    locale: str,
    *,
    reply: str | None = None,
    model: bool = False,
    summary: str | None = None,
    **row,
):
    params = _row(day, **row)
    return resolve_film_title(
        enabled=None,
        title_override=params["title"] or None,
        subtitle_override=params["subtitle"] or None,
        clips=[],
        stories=FilmStories(summary=summary),
        config=_config(locale, model=model),
        memory_type="special_day",
        date_range=_span(day),
        person_names=[],
        memory_preset_params=params,
        # WHY: the title reader is a model call, the one boundary a title crosses.
        subtitle_reader=lambda: Reader(
            reply, "", back_title="Family dinner 2021", back_subtitle=""
        ),
    )


@pytest.mark.parametrize("locale", [code for code in SUPPORTED_LOCALES if code != "en"])
def test_a_day_titled_in_english_is_its_holiday_or_date_in_every_other_language(locale):
    christmas, _, christmas_source = _titled(_CHRISTMAS, locale, summary="Christmas dinner")
    plain, _, plain_source = _titled(_PLAIN, locale)

    assert (christmas, christmas_source) == (_AT_CHRISTMAS[locale], "occasion")
    assert (plain, plain_source) == (_ON_A_PLAIN_DAY[locale], "fallback")


@pytest.mark.parametrize("locale", SUPPORTED_LOCALES)
def test_a_day_with_no_title_at_all_is_named_the_same_way(locale):
    assert (
        _titled(_CHRISTMAS, locale, title="", summary="Christmas dinner")[0]
        == _AT_CHRISTMAS[locale]
    )
    assert _titled(_PLAIN, locale, title="")[0] == _ON_A_PLAIN_DAY[locale]


def test_a_catalogue_title_in_the_films_language_still_stands():
    assert _titled(_CHRISTMAS, "en")[0] == "A family day at home"
    assert _titled(_CHRISTMAS, "fr", title="Le grand repas", title_locale="fr")[0] == (
        "Le grand repas"
    )


def test_a_catalogue_subtitle_goes_with_its_language():
    assert _titled(_PLAIN, "fr", subtitle="Lunch in the garden")[1] is None
    assert _titled(_PLAIN, "fr", title="", subtitle="Lunch in the garden")[1] is None
    assert _titled(_PLAIN, "en", subtitle="Lunch in the garden")[1] == "Lunch in the garden"


def test_a_faithful_translation_may_name_an_occasion_and_refusal_keeps_the_holiday():
    better = _titled(
        _CHRISTMAS, "fr", model=True, title="Family dinner 2021", reply="Le repas en famille 2021"
    )
    refused = _titled(_CHRISTMAS, "fr", model=True, reply=None, summary="Le sapin de Noël")

    assert (better[0], better[2]) == ("Le repas en famille 2021", "model")
    assert (refused[0], refused[2]) == ("Noël · 2021", "occasion")


@pytest.mark.parametrize("bare", ["Décembre 2021", "25 décembre 2021"])
def test_a_model_title_that_is_only_a_date_is_refused(bare):
    from immich_memories.titles.title_guards import refusing_contentless_title

    kept = refusing_contentless_title(
        TitleSuggestion(title=bare), "special_day", "2021-12-25", "2021-12-25", (), "fr"
    )

    assert kept is None


def test_the_home_countrys_holiday_is_named_only_in_a_language_its_calendar_speaks(at_home_in):
    at_home_in("BE")

    assert _titled(_ASSUMPTION, "fr", summary="Assomption")[0] == "Assomption · 2021"
    assert _titled(_ASSUMPTION, "cs", summary="Assomption")[0] == "15. srpna 2021"
    at_home_in(None)
    assert _titled(_ASSUMPTION, "fr", summary="Assomption")[0] == "15 août 2021"


def test_a_holiday_that_moves_by_country_waits_for_the_home_country(at_home_in):
    mothers_day = date(2021, 5, 9)

    at_home_in(None)
    assert _titled(mothers_day, "fr", summary="La fête des mères")[0] == "9 mai 2021"
    at_home_in("BE")
    assert _titled(mothers_day, "fr", summary="La fête des mères")[0] == "Fête des mères · 2021"


def test_the_households_own_day_keeps_the_name_it_was_given():
    config = _config("fr")
    config.automation.extra_holidays = ["06-24: Fête du village"]

    title = special_day_title(
        config,
        {},
        "special_day",
        _PLAIN,
        stories=FilmStories(summary="Le bal de la fête du village"),
    )

    assert title == ("Fête du village · 2021", "occasion")


def test_a_run_that_ends_after_midnight_is_dated_by_the_day_it_began():
    late = DateRange(start=datetime(2021, 6, 30, 18), end=datetime(2021, 7, 1, 3))

    title, _ = template_title(
        _config("fr"), memory_type="special_day", date_range=late, person_name=None
    )

    assert title == "30 juin 2021"


@pytest.mark.parametrize(
    ("day", "expected"), [(_CHRISTMAS, "25 décembre 2021"), (_PLAIN, "24 juin 2021")]
)
def test_a_kept_cut_with_no_title_gets_it_on_the_card_and_in_immich(tmp_path, day, expected):
    from immich_memories.generate import GenerationParams
    from immich_memories.generate_settings import build_title_settings
    from immich_memories.operations.film_labelling import label_for_cut
    from immich_memories.processing.render_inputs import write_cut_titles

    config = _config("fr")
    # The record the reported film left: its row, and no title.
    write_cut_titles(tmp_path, title=None, subtitle=None, source=None, preset_params=_row(day))
    params = GenerationParams(
        clips=[],
        output_path=tmp_path / "film.mp4",
        config=config,
        memory_type="special_day",
        memory_preset_params=_row(day),
        date_start=day,
        date_end=day,
    )

    settings = build_title_settings(params, config, [])
    label = label_for_cut(
        config, memory_type="special_day", date_start=day, date_end=day, attempt_dir=tmp_path
    )

    assert settings is not None and settings.title_override == expected
    assert label is not None and label.description == expected


def test_the_notification_names_the_day(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from immich_memories.operations.film_labelling import title_for_run
    from immich_memories.processing.render_inputs import write_cut_titles

    write_cut_titles(
        tmp_path, title=None, subtitle=None, source=None, preset_params=_row(_CHRISTMAS)
    )
    # WHY: the run index lives in the store; only where the cut is kept matters here.
    monkeypatch.setattr(
        "immich_memories.operations.run_index.attempt_dir_for_run", lambda *_a, **_k: tmp_path
    )
    run = SimpleNamespace(
        run_id="r1",
        memory_type="special_day",
        date_range_start=_CHRISTMAS,
        date_range_end=_CHRISTMAS,
        person_name=None,
    )

    assert title_for_run(_config("fr"), run, store=None) == "25 décembre 2021"


@pytest.mark.parametrize("locale", SUPPORTED_LOCALES)
def test_the_shown_file_name_never_carries_the_month(locale, tmp_path):
    from immich_memories.filename_builder import build_memory_output_path
    from immich_memories.operations.shown_film_name import shown_film_name_for

    disk = build_memory_output_path(
        output_dir=tmp_path,
        person_names=[],
        memory_type="special_day",
        date_range=_span(_CHRISTMAS),
        container="mp4",
    ).name
    shown = shown_film_name_for(_config(locale), disk, memory_type="special_day", person_name=None)

    assert "20211225" in shown
    assert get_month_name(12, locale) not in shown


def test_the_home_country_lookup_is_the_real_one():
    assert home_country.known_home_country(Config()) is None


def test_a_holiday_on_the_calendar_alone_does_not_name_the_day():
    assert _titled(_CHRISTMAS, "fr", title="") == ("25 décembre 2021", None, "fallback")
