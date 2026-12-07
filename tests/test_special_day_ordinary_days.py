"""Ordinary days are the code's call, and a title names a birth only on its date (#2667).

On a stored French catalogue the day question called a house move and trip days abroad ordinary,
while a small evening at home with the household and nothing else on it stayed in. And the title
written from a day's facts said "Anniversaire de <someone>" on days nobody was born on. Every
name and place below is made up.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from immich_memories.analysis.special_days.facts_title import TITLE_VERSION
from immich_memories.analysis.special_days.title import birth_named_on_its_date
from immich_memories.automation.special_day_scan import scan_year
from immich_memories.config.models.llm import LLMConfig
from immich_memories.i18n import SUPPORTED_LOCALES, film_text
from tests.picture_fake import PictureFake

_DAY = date(2022, 5, 14)
_HOME = (50.80, 4.40)
# About 67 km due north: away from home.
_AWAY = (51.40, 4.40)
_HOUSEHOLD = {"kit": "daughter", "pat": "partner"}


def _picture(hour: int, minute: int, *, at: tuple[float, float], people: tuple[str, ...]):
    return PictureFake(
        id=f"p-{hour:02d}-{minute:02d}",
        file_created_at=datetime(_DAY.year, _DAY.month, _DAY.day, hour, minute, tzinfo=UTC),
        exif_info=SimpleNamespace(
            city="Anytown", state=None, country="Belgium", latitude=at[0], longitude=at[1]
        ),
        people=[SimpleNamespace(name=name, id=name.split()[0].lower()) for name in people],
        is_favorite=False,
        is_video=False,
        duration_seconds=None,
        llm_description="a family in a bright room",
    )


def _day(
    *,
    per_hour: int = 3,
    at: tuple[float, float] = _HOME,
    people: tuple[str, ...] = ("Kit Example", "Pat Example"),
) -> list:
    """Eight hours of pictures; three an hour is a small day (24), five a big one (40)."""
    step = 60 // per_hour
    return [
        _picture(hour, step * n, at=at, people=people)
        for hour in range(10, 18)
        for n in range(per_hour)
    ]


class _Reader:
    """The text model: the day question answers `special`, the title question `title`."""

    # WHY: the text model is the one external boundary; it records what it was asked.
    def __init__(self, *, special: bool = True, title: str = "Un goûter au jardin") -> None:
        self.special = special
        self.title = title

    def __call__(self, prompt: str, *_args, **_kwargs) -> str:
        if TITLE_VERSION in prompt:
            return json.dumps({"title": self.title})
        if not self.special:
            return json.dumps({"special": False})
        return json.dumps({"special": True, "title": "Un goûter", "subtitle": "", "what": "tea"})


def _scanned(library: list, monkeypatch, reader: _Reader | None = None, **kwargs) -> dict:
    # WHY: the month reading is a model call; it proposes the one run of the library.
    monkeypatch.setattr(
        "immich_memories.analysis.special_days.sequence._read",
        lambda *_a, **_k: json.dumps({"occasions": [{"run": "R1", "what": "an afternoon"}]}),
    )
    reader = reader or _Reader()
    # WHY: the day question and the title question go to the text model; `reader` answers both.
    with (
        patch("immich_memories.analysis.special_days.detection._ask", side_effect=reader),
        patch("immich_memories.analysis.special_days.facts_title._ask", side_effect=reader),
    ):
        found = scan_year(
            library,
            llm_config=LLMConfig(),
            home=_HOME,
            locale="fr",
            close_family=kwargs.pop("close_family", _HOUSEHOLD),
            **kwargs,
        )
    return {entry.day: entry.title for entry in found}


class TestTheCodesRule:
    def test_a_small_day_at_home_with_the_household_is_not_kept(self, monkeypatch) -> None:
        """Even when the day question calls it an occasion."""
        assert _scanned(_day(), monkeypatch) == {}

    def test_a_big_day_is_kept(self, monkeypatch) -> None:
        assert _scanned(_day(per_hour=5), monkeypatch) == {_DAY: "Un goûter au jardin"}

    def test_a_day_away_from_home_is_kept(self, monkeypatch) -> None:
        assert _scanned(_day(at=_AWAY), monkeypatch) == {_DAY: "Un goûter au jardin"}

    def test_a_day_with_someone_from_outside_the_household_is_kept(self, monkeypatch) -> None:
        visited = _day(people=("Kit Example", "Remy Visitor"))

        assert _scanned(visited, monkeypatch) == {_DAY: "Un goûter au jardin"}

    def test_a_grandparent_is_outside_the_household(self, monkeypatch) -> None:
        visited = _day(people=("Kit Example", "Lou Example"))

        titles = _scanned(visited, monkeypatch, close_family={**_HOUSEHOLD, "lou": "parent"})

        assert titles == {_DAY: "Un goûter au jardin"}

    def test_a_birthday_the_registry_knows_is_kept(self, monkeypatch) -> None:
        titles = _scanned(_day(), monkeypatch, births={date(2016, 5, 14): ("Kit Example",)})

        assert titles == {_DAY: "Un goûter au jardin"}

    def test_a_celebration_the_pictures_show_is_kept(self, monkeypatch) -> None:
        day = _day()

        titles = _scanned(day, monkeypatch, activities={p.id: "celebration" for p in day[:6]})

        assert titles == {_DAY: "Un goûter au jardin"}

    def test_without_a_model_the_rule_applies_too(self) -> None:
        starred = [PictureFake(**{**p.__dict__, "is_favorite": True}) for p in _day()]

        found = scan_year(
            starred, llm_config=None, home=_HOME, reader="rules", close_family=_HOUSEHOLD
        )

        assert found == []


class TestTheDayQuestionNoLongerDrops:
    def test_a_day_it_calls_ordinary_is_kept_and_titled_from_its_facts(self, monkeypatch) -> None:
        reader = _Reader(special=False, title="Le déménagement")

        assert _scanned(_day(at=_AWAY), monkeypatch, reader) == {_DAY: "Le déménagement"}

    def test_with_no_title_from_its_facts_it_is_named_by_its_place(self, monkeypatch) -> None:
        reader = _Reader(special=False, title="")

        assert _scanned(_day(at=_AWAY), monkeypatch, reader) == {_DAY: "Une journée à Anytown"}

    def test_a_small_day_at_home_it_calls_ordinary_is_still_dropped(self, monkeypatch) -> None:
        assert _scanned(_day(), monkeypatch, _Reader(special=False)) == {}


class TestABirthOnlyOnItsDate:
    def test_a_birthday_nobody_has_that_day_gets_the_plain_title(self, monkeypatch) -> None:
        reader = _Reader(title="Anniversaire de Kit")

        assert _scanned(_day(at=_AWAY), monkeypatch, reader) == {_DAY: "Une journée à Anytown"}

    def test_a_birthday_the_registry_backs_keeps_its_title(self, monkeypatch) -> None:
        reader = _Reader(title="Anniversaire de Kit")

        titles = _scanned(
            _day(at=_AWAY), monkeypatch, reader, births={date(2016, 5, 14): ("Kit Example",)}
        )

        assert titles == {_DAY: "Anniversaire de Kit"}

    def test_someone_elses_birthday_gets_the_plain_title(self, monkeypatch) -> None:
        reader = _Reader(title="Anniversaire de Pat")

        titles = _scanned(
            _day(at=_AWAY), monkeypatch, reader, births={date(2016, 5, 14): ("Kit Example",)}
        )

        assert titles == {_DAY: "Une journée à Anytown"}

    def test_a_birth_on_a_day_nobody_was_born_gets_the_plain_title(self, monkeypatch) -> None:
        reader = _Reader(title="Naissance de Kit")

        assert _scanned(_day(at=_AWAY), monkeypatch, reader) == {_DAY: "Une journée à Anytown"}

    def test_an_english_birthday_on_a_french_install_is_refused_too(self, monkeypatch) -> None:
        reader = _Reader(title="Birthday Celebrations")

        assert _scanned(_day(at=_AWAY), monkeypatch, reader) == {_DAY: "Une journée à Anytown"}


@pytest.mark.parametrize("locale", sorted(SUPPORTED_LOCALES))
def test_every_languages_own_birth_and_birthday_titles_need_the_date(locale: str) -> None:
    """The words come from the app's own catalogue, so a new language is covered by its
    translation, not by a list here."""
    for key in ("story.birthday", "title.birth"):
        title = film_text(key, locale, name="Kit")

        assert not birth_named_on_its_date(title, whose=(), people=("Kit",), locale=locale)
        assert birth_named_on_its_date(title, whose=("Kit",), people=("Kit",), locale=locale)


def test_a_title_naming_no_birth_needs_no_date() -> None:
    assert birth_named_on_its_date("Un goûter au jardin", whose=(), people=("Kit",), locale="fr")


def test_a_birthday_in_a_newborns_crowd_is_not_thinned(monkeypatch) -> None:
    """The crowd of a newborn's weeks thinned the owner's own birthday with them."""
    first = date(2024, 2, 8)
    days = [date.fromordinal(first.toordinal() + n) for n in range(20)]
    birthday = days[12]
    library = [
        PictureFake(
            id=f"p-{day:%m%d}-{hour}-{n}",
            file_created_at=datetime(day.year, day.month, day.day, hour, 20 * n, tzinfo=UTC),
            exif_info=SimpleNamespace(city="Anytown", state=None, country=None),
            people=[],
            is_favorite=False,
            is_video=False,
            duration_seconds=None,
        )
        for day in days
        for hour in range(10, 18)
        for n in range(3)
    ]
    said = ("A baby lying on a blanket", "A man holding a baby", "A baby sleeping in a crib")
    captions = {p.id: said[i % 3] for i, p in enumerate(library)}
    # WHY: the month reading is a model call; it proposes every run of the month.
    monkeypatch.setattr(
        "immich_memories.analysis.special_days.sequence._read",
        lambda *_a, **_k: json.dumps(
            {"occasions": [{"run": f"R{n}", "what": "a baby"} for n in range(1, 31)]}
        ),
    )
    reader = _Reader(title="Un bébé")
    # WHY: the day question and the title question go to the text model; `reader` answers both.
    with (
        patch("immich_memories.analysis.special_days.detection._ask", side_effect=reader),
        patch("immich_memories.analysis.special_days.facts_title._ask", side_effect=reader),
    ):
        found = scan_year(
            library,
            llm_config=LLMConfig(),
            home=None,
            captions=captions,
            births={date(1990, birthday.month, birthday.day): ("Robin Example",)},
        )

    kept = {entry.day for entry in found}
    assert birthday in kept
    assert len(kept) < len(days) / 2
