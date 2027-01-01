"""Names and years belong to the film, and a subtitle should fit more than one shot."""

from datetime import datetime

import pytest

from immich_memories.processing.render_inputs import CutTitles
from immich_memories.timeperiod import DateRange
from immich_memories.titles.film_stories import FilmStories, FilmStory
from immich_memories.titles.film_subtitle import broken_name_list
from immich_memories.titles.film_title import resolve_film_title
from immich_memories.titles.title_source import TitleSource
from tests.test_film_subtitle import _config


def _broken(title, locale="fr"):
    return broken_name_list(
        title,
        locale=locale,
        people=[],
        places=(),
        stories=FilmStories(
            stories=(FilmStory("The picnic", "major", people=("Kit Example",)),),
            places=("Lakeview", "Hillford"),
        ),
    )


@pytest.mark.parametrize(
    ("title", "language"),
    [
        ("Lakeview, Kit et 2030", "fr"),
        ("Lakeview et Kit en 2030", "fr"),
        ("Kit and Lakeview in 2030", "en"),
        ("Lakeview, Kit und 2030", "de"),
        ("Lakeview et Noé en 2030", "fr"),
        ("Nia and Lakeview in 2030", "en"),
    ],
)
def test_a_mixed_list_or_a_year_as_the_last_name_is_rejected(title, language):
    assert _broken(title, language)


def test_places_and_people_in_a_real_title_or_an_owner_title_stay():
    actual = "Kit et le pique-nique à Lakeview en 2030"
    assert not _broken(actual)
    own = "Lakeview et Kit en 2030"
    day = datetime(2030, 4, 18)
    assert resolve_film_title(
        enabled=True,
        title_override=own,
        clips=[],
        config=_config("fr"),
        memory_type="special_day",
        date_range=DateRange(day, day.replace(hour=22)),
        person_names=[],
    ) == (own, None, TitleSource.OVERRIDE)


@pytest.mark.parametrize(
    "title",
    ["Lakeview et Hillford en 2030", "Kit et Noé en 2030", "Lakeview et la régate en 2030"],
)
def test_two_towns_two_people_or_an_event_can_name_a_film(title):
    assert not _broken(title)


def _year(answer, stories, *, typed=None):
    saved = CutTitles("2030", answer, "fallback", {})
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
        saved_card=saved,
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


def test_a_repeated_name_missing_from_the_people_field_cannot_back_a_single_scene():
    stories = (
        FilmStory("Kit learns to skate", "major"),
        FilmStory("Kit racing in the pool", "major"),
        FilmStory("Kit by the lake", "major"),
    )
    assert _year("Kit learns to skate", stories) is None


def test_several_stories_from_the_same_day_do_not_make_a_yearly_theme():
    practice = FilmStory("Swimming lesson", "major", days=("2030-02-01",))
    race = FilmStory("Swimming race", "major", days=practice.days)
    trip = FilmStory("The train ride", "minor", days=("2030-06-02",))
    assert _year("Swimming with the team", (practice, race, trip)) is None
    away = FilmStory("Swimming at the beach", "major", days=("2030-07-12",))
    assert _year("Swimming with the team", (practice, away, trip)) == "Swimming with the team"


def test_a_rejected_catalogue_translation_cannot_license_an_unrelated_subtitle():
    from immich_memories.titles.film_subtitle import checked_day_lines

    stories = FilmStories(stories=(FilmStory("At the station", "major"),))
    assert checked_day_lines(
        "Leaving Oakford",
        "A day at home",
        params={"subtitle": "A train arrives"},
        stories=stories,
        people=[],
        locale="en",
    ) == ("Leaving Oakford", None)
