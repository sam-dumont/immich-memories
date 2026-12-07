"""A French title survives the title guard, and an event's title is written from its facts (#2667).

On a French catalogue the guard dropped every possessive title: "Anniversaire de Kit" read as a
claim that the day was in a place called Kit. Its word lists were English, so "Noël" and "Dimanche"
were inventions too. An event's title is asked from a short list of what its pictures record, with
nobody's name in it. Every name and place below is made up.
"""

from __future__ import annotations

import json
from collections import Counter
from datetime import UTC, date, datetime
from types import SimpleNamespace

import pytest

from immich_memories.analysis.special_days.event_title import (
    EVENT_TITLE_VERSION,
    EventFacts,
    facts_text,
    title_prompt,
)
from immich_memories.analysis.special_days.title import title_the_day_can_keep
from immich_memories.automation.special_day_scan import scan_year
from tests.picture_fake import PictureFake

_DAY = date(2022, 5, 14)
_BORN = date(2022, 6, 2)


def _picture(
    when: date,
    hour: int,
    *,
    city: str | None = "Anytown",
    people: tuple[str, ...] = ("Kit Example",),
    minute: int = 0,
) -> PictureFake:
    located = city is not None
    return PictureFake(
        id=f"p-{when:%m%d}-{hour:02d}-{minute:02d}",
        file_created_at=datetime(when.year, when.month, when.day, hour, minute, tzinfo=UTC),
        exif_info=SimpleNamespace(
            city=city,
            state=None,
            country="Belgium" if located else None,
            latitude=50.8 if located else None,
            longitude=4.4 if located else None,
        ),
        people=[SimpleNamespace(name=name, id=name.split()[0].lower()) for name in people],
        is_favorite=False,
        is_video=False,
        duration_seconds=None,
        llm_description="children around a table with a cake",
    )


def _day(when: date = _DAY, **kwargs) -> list:
    return [_picture(when, hour, minute=m, **kwargs) for hour in range(10, 18) for m in (0, 30)]


def _keep(title: str, day: list, locale: str = "fr") -> str:
    return title_the_day_can_keep(title, day, evidence="", locale=locale)


class TestAPersonIsNotAPlace:
    @pytest.mark.parametrize("title", ["Anniversaire de Kit", "Le voyage de Kit"])
    def test_a_title_about_someone_on_the_days_pictures_is_kept(self, title: str) -> None:
        assert _keep(title, _day()) == title

    def test_an_invented_place_after_de_is_still_refused(self) -> None:
        """The check "de" was put there for: a circuit the day never went to."""
        assert _keep("Circuit de Farplace", _day()) == ""

    def test_a_name_nobody_on_the_pictures_carries_is_still_read_as_a_place(self) -> None:
        assert _keep("Anniversaire de Remy", _day()) == ""

    def test_a_place_after_a_french_preposition_is_checked(self) -> None:
        assert _keep("Week-end à Farplace", _day()) == ""
        assert _keep("Week-end à Anytown", _day()) == "Week-end à Anytown"


class TestTheInstallsCalendarWords:
    @pytest.mark.parametrize("title", ["Le réveillon de Noël", "Fête de Pâques en famille"])
    def test_a_public_holiday_in_the_installs_language_is_not_a_place(self, title: str) -> None:
        assert _keep(title, _day()) == title

    def test_a_weekday_in_the_installs_language_names_nothing(self) -> None:
        unplaced = _day(city=None, people=())

        assert _keep("Promenade du Dimanche", unplaced) == "Promenade du Dimanche"

    def test_a_feast_that_is_not_a_public_holiday_still_needs_the_day_to_name_it(self) -> None:
        unplaced = _day(city=None, people=())

        assert _keep("Fête de la Saint-Nicolas", unplaced) == ""

    @pytest.mark.parametrize("title", ["Lundi 13 août", "Samedi 2 mars 2024"])
    def test_a_date_in_the_installs_language_is_not_a_title(self, title: str) -> None:
        assert _keep(title, _day()) == ""


class TestEnglishTitlesAsBefore:
    def test_a_date_is_not_a_title(self) -> None:
        assert _keep("Monday 13 August 2007", _day(), locale="en") == ""

    def test_a_verb_after_to_is_not_a_place(self) -> None:
        assert _keep("A Day to Remember", _day(), locale="en") == "A Day to Remember"

    def test_an_invented_place_is_refused(self) -> None:
        assert _keep("A day in Farplace", _day(), locale="en") == ""
        assert _keep("A day in Anytown", _day(), locale="en") == "A day in Anytown"

    def test_a_french_holiday_is_not_an_english_word(self) -> None:
        assert _keep("Le réveillon de Noël", _day(), locale="en") == ""


def _facts(**changes) -> EventFacts:
    facts = EventFacts(
        pictures=42,
        hours=6,
        near_home=False,
        towns=Counter({"Racetown": 40, "Someplace": 2}),
        acts=Counter({"celebration": 9, "eating-drinking": 4, "posing": 20}),
        said=("cyclists crossing a finish line", "a podium with flowers"),
    )
    return EventFacts(**{**facts.__dict__, **changes})


class TestTheFactsList:
    def test_the_facts_say_the_event_where_and_what_it_showed_and_nobody(self) -> None:
        assert facts_text(_facts()) == "\n".join(
            [
                "THE EVENT: 42 pictures over 6 hours, away from home.",
                "WHERE: Racetown; Someplace",
                "WHAT THE PICTURES SHOW: a celebration (9), a meal (4)",
                "SOME OF THEM, in order:",
                "- cyclists crossing a finish line",
                "- a podium with flowers",
            ]
        )

    def test_an_unplaced_event_says_so(self) -> None:
        text = facts_text(_facts(near_home=None, towns=Counter(), said=()))

        assert "THE EVENT: 42 pictures over 6 hours, place not recorded." in text
        assert "WHERE" not in text and "SOME OF THEM" not in text

    def test_the_prompt_carries_its_version_the_facts_and_the_language(self) -> None:
        prompt = title_prompt(_facts(), "fr")

        first, *rest = prompt.splitlines()
        assert first.endswith(EVENT_TITLE_VERSION)
        assert facts_text(_facts()) in prompt
        assert "its title in French, at most 6 words" in prompt
        assert prompt.rstrip().endswith('JSON only: {"event":"yes or no","title":"..."}')


class TestTheScanNamesAnEventFromItsFacts:
    def test_the_events_title_is_written_from_its_facts(self, monkeypatch) -> None:
        from tests.test_special_day_occasions import _HOME, _LLM, _a_race

        prompts: list[str] = []

        def reader(prompt: str, *_a, **_k) -> str:
            prompts.append(prompt)
            return json.dumps({"event": "yes", "title": "Course cycliste"})

        # WHY: the event title is the scan's one text-model call.
        monkeypatch.setattr("immich_memories.analysis.special_days.event_title._ask", reader)
        race = _a_race(_DAY)
        found = scan_year(
            race,
            llm_config=_LLM,
            home=_HOME,
            locale="fr",
            activities={p.id: "celebration" for p in race},
            captions={p.id: "a podium with flowers" for p in race},
        )

        assert [(entry.day, entry.title) for entry in found] == [(_DAY, "Course cycliste")]
        assert "THE EVENT: 21 pictures over 7 hours, away from home." in prompts[0]
        assert "WHERE: Racetown" in prompts[0]
        assert "WHAT THE PICTURES SHOW: a celebration (21)" in prompts[0]
        assert "- a podium with flowers" in prompts[0]

    def test_an_invented_place_leaves_the_event_unnamed_and_the_day_out(self, monkeypatch) -> None:
        from tests.test_special_day_occasions import _HOME, _LLM, _a_race

        # WHY: the event title is the scan's one text-model call.
        monkeypatch.setattr(
            "immich_memories.analysis.special_days.event_title._ask",
            lambda *_a, **_k: json.dumps({"event": "yes", "title": "Course à Farplace"}),
        )

        assert scan_year(_a_race(_DAY), llm_config=_LLM, home=_HOME, locale="fr") == []


class TestTheActivityHeadsReachTheScan:
    def test_the_banked_activity_of_each_picture_is_read_from_the_store(self) -> None:
        from immich_memories.cache.embedding_cache import HeadFactStore
        from immich_memories.cli.special_days_cmd import _activities
        from immich_memories.config.loader import Config
        from immich_memories.triage.heads import HeadFact
        from tests.annotation_rows import annotation_store

        store = annotation_store()
        config = Config()
        version = config.editorial.active_head_versions["activity"]
        HeadFactStore(store).remember_facts(
            {
                "p-1": [HeadFact("activity", "celebration", 0.9, version)],
                "p-2": [HeadFact("activity", "playing", 0.8, "an-older-head")],
            },
            encoder_key="test-encoder",
        )
        pictures = [SimpleNamespace(id="p-1"), SimpleNamespace(id="p-2")]

        assert _activities(pictures, store, config) == {"p-1": "celebration"}
        assert _activities(pictures, None, config) == {}
