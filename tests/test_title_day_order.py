"""A day is written one way in a film, whatever writes it.

An English On This Day film was titled "July 21 · 2025" and a holiday film of the same day
"21 July · 2025", with "21 July" captions under both. A German holiday film said "21 Juli"
under captions saying "21. Juli".
"""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest

from immich_memories.analysis.stories.names import span_label
from immich_memories.config.loader import Config
from immich_memories.i18n import SUPPORTED_LOCALES
from immich_memories.memory_types.factory import holiday_label
from immich_memories.processing.clip_caption import captions_for_timeline
from immich_memories.titles.film_title import special_day_title
from immich_memories.titles.text_builder import SelectionType, generate_title

_DAY = date(2025, 7, 21)
_WRITTEN = {
    "en": ("21 July", "21 July 2025"),
    "fr": ("21 juillet", "21 juillet 2025"),
    "nl": ("21 juli", "21 juli 2025"),
    "de": ("21. Juli", "21. Juli 2025"),
    "es": ("21 de julio", "21 de julio de 2025"),
    "it": ("21 luglio", "21 luglio 2025"),
    "pt-BR": ("21 de julho", "21 de julho de 2025"),
    "pt-PT": ("21 de julho", "21 de julho de 2025"),
    "pl": ("21 lipca", "21 lipca 2025"),
    "cs": ("21. července", "21. července 2025"),
    "sv": ("21 juli", "21 juli 2025"),
    "ru": ("21 июля", "21 июля 2025 г."),
    "ja": ("7月21日", "2025年7月21日"),
    "zh-Hans": ("7月21日", "2025年7月21日"),
    "ko": ("7월 21일", "2025년 7월 21일"),
}


def _caption(days: tuple[str, ...], locale: str) -> str:
    clips = [SimpleNamespace(date=day, location_name=None) for day in days]
    return captions_for_timeline(clips, locale_code=locale)[0].date


def test_every_film_language_is_covered():
    assert set(_WRITTEN) == set(SUPPORTED_LOCALES)


@pytest.mark.parametrize("locale", _WRITTEN)
def test_a_day_without_its_year_is_written_one_way(locale):
    iso = _DAY.isoformat()
    on_this_day = generate_title(
        SelectionType.ON_THIS_DAY, start_date=_DAY, end_date=_DAY, locale=locale
    )

    assert {
        "on this day": on_this_day.main_title,
        "holiday": holiday_label("07-21", 2025, locale),
        "story": span_label(iso, iso, locale),
        "caption": _caption((iso, "2025-08-02"), locale),
    } == dict.fromkeys(("on this day", "holiday", "story", "caption"), _WRITTEN[locale][0])


@pytest.mark.parametrize("locale", _WRITTEN)
def test_a_day_with_its_year_is_written_one_way(locale):
    iso = _DAY.isoformat()
    config = Config(title_screens={"locale": locale})
    special_day = special_day_title(config, {}, "special_day", _DAY)

    assert special_day is not None
    assert {
        "special day": special_day[0],
        "story": span_label(iso, iso, locale, year=True),
        "caption": _caption((iso, "2026-08-02"), locale),
    } == dict.fromkeys(("special day", "story", "caption"), _WRITTEN[locale][1])
