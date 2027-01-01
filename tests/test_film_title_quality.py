"""Names and years belong to the film, and a subtitle should fit more than one shot."""

import json
from datetime import datetime

import pytest

from immich_memories.timeperiod import DateRange
from immich_memories.titles.film_stories import FilmStories, FilmStory
from immich_memories.titles.film_title import resolve_film_title
from immich_memories.titles.title_source import TitleSource
from immich_memories.titles.title_suggestion import TitleSuggestion
from tests.test_film_subtitle import FakeJudge, _config


def _day(title, locale="fr", *, override=None):
    day = datetime(2030, 4, 18)
    return resolve_film_title(
        enabled=True,
        title_override=override,
        clips=[],
        config=_config(locale),
        memory_type="special_day",
        date_range=DateRange(day, day.replace(hour=22)),
        person_names=[],
        stories=FilmStories(
            stories=(FilmStory("The picnic", "major", people=("Kit Example",)),),
            places=("Lakeview",),
        ),
        ask=lambda **_: TitleSuggestion(title=title),
    )


@pytest.mark.parametrize(
    ("title", "language"),
    [
        ("Lakeview, Kit et 2030", "fr"),
        ("Lakeview et Kit en 2030", "fr"),
        ("Kit and Lakeview in 2030", "en"),
        ("Lakeview, Kit und 2030", "de"),
    ],
)
def test_a_mixed_list_or_a_year_as_the_last_name_falls_back_to_the_day(title, language):
    assert _day(title, language)[2] == TitleSource.FALLBACK


def test_places_and_people_in_a_real_title_or_an_owner_title_stay():
    actual = "Kit et le pique-nique à Lakeview en 2030"
    assert _day(actual)[0] == actual
    own = "Lakeview et Kit en 2030"
    assert _day("unused", override=own)[0] == own


def _year(answer, stories, *, typed=None):
    reader = FakeJudge(json.dumps({"subtitle": answer}))
    return resolve_film_title(
        enabled=True,
        title_override=None,
        subtitle_override=typed,
        clips=[],
        config=_config(),
        memory_type="year_in_review",
        date_range=DateRange(datetime(2030, 1, 1), datetime(2030, 12, 31)),
        person_names=[],
        stories=FilmStories(
            stories=stories,
            thesis="Kit learns to skate and swims with the team.",
            summary="Kit learns to skate. The team swims at the lake and races at the pool.",
        ),
        subtitle_reader=lambda: reader,
    )[1]


_STORIES = (
    FilmStory("Kit learns to skate", "major", people=("Kit",)),
    FilmStory("Swimming at the lake", "major", people=("Kit",)),
    FilmStory("Swimming at the pool", "major", people=("Kit",)),
)


def test_one_scene_is_not_the_year_even_when_the_same_person_is_in_every_story():
    assert _year("Kit learns to skate", _STORIES) is None
    assert _year("Kit learns to skate", ()) is None
    assert _year("Kit learns to skate", _STORIES, typed="The first lesson") == "The first lesson"


def test_a_subtitle_may_name_a_theme_shared_across_the_year():
    assert _year("Swimming with the team", _STORIES) == "Swimming with the team"
