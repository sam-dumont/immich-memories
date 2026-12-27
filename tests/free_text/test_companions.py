"""Every word a photo can show counts: the city AND the night, with the head noun leading."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest

from immich_memories.free_text.lexicon import Lexicon
from immich_memories.free_text.library import LibraryPicture, LibraryView
from immich_memories.free_text.trace import explain
from immich_memories.free_text.translate import Ask, household_of, translate
from tests.free_text.banked import QuestionAsker
from tests.free_text.eval_library import AWAY, HOME

CAPTIONS = {
    "city": "A city with tall buildings",
    "citynight": "A city street at night",
    "forestnight": "A tent in a forest at night",
    "dogsofa": "A dog sleeping on a sofa",
    "dog": "A dog running on grass",
    "womandogsofa": "A woman with a dog on a sofa",
    "horse": "A horse in a field",
    "beach": "A sandy beach",
    "flowermarket": "Buckets of flowers at a market",
    "flower": "Flowers in a vase",
    "market": "A market with fruit",
    "cake": "A chocolate cake",
    "birthdaycake": "A birthday cake with candles",
    "church": "An old church",
    "mountain": "Mountains above a valley",
    "hiker": "A hiker on a mountain trail",
    "hiking": "Two people hiking along a mountain path",
}


def _library() -> LibraryView:
    start = datetime(2020, 1, 1, 12, tzinfo=UTC)
    home = {"latitude": HOME[0], "longitude": HOME[1]}
    pictures = [
        LibraryPicture(
            f"{name}-{n}", start + timedelta(days=60 * n + 2 * at), "photo", caption=caption, **home
        )
        for at, (name, caption) in enumerate(CAPTIONS.items())
        for n in range(14)
    ]
    away = {"latitude": AWAY[0], "longitude": AWAY[1]}
    pictures += [
        LibraryPicture(
            f"away-{n}",
            datetime(2021, 8, 1 + n, 12, tzinfo=UTC),
            "photo",
            caption="A plate of cheese",
            **away,
        )
        for n in range(8)
    ]
    return LibraryView(tuple(sorted(pictures, key=lambda p: p.taken_at)), {}, 0.3, None)


def _ask(
    request: str,
    lexicon: Lexicon,
    *,
    what: Sequence[str],
    where: Sequence[str] = (),
    when: Sequence[str] = (),
    answers: Mapping[str, Any] | None = None,
) -> tuple[Ask, QuestionAsker]:
    view = _library()
    read = {"who": [], "when": list(when), "where": list(where), "what": list(what)}
    # WHY: stands in for the model server answering the translation's questions. A question
    # about the place is not banked: asking one fails the test.
    asker = QuestionAsker(
        {
            "Split the owner's request": read,
            "would be written on something": {"reason": "", "choices": []},
            "one single occasion": {"reason": "", "choice": "many occasions"},
            "name the main subject itself too": {"reason": "", "choices": []},
            "Give the date range": {"date_from": None, "date_to": None},
            "time_words gave no dates": lambda schema: {
                "reason": "",
                "choice": next(
                    o for o in schema["properties"]["choice"]["enum"] if o.startswith("how the")
                ),
            },
            "main subject (subject)": {"reason": "", "choice": "a thing"},
            **(answers or {}),
        }
    )
    household = household_of(view, home_base=HOME)
    return translate(request, view, household, lexicon, asker, today=date(2026, 1, 1)), asker


def _groups(asked: Ask) -> set[str]:
    return {picture.asset_id.rsplit("-", 1)[0] for picture in asked.pool.pictures}


@pytest.mark.parametrize(
    ("request_text", "parts", "groups"),
    [
        ("a city at night", {"what": ["a city"], "when": ["at night"]}, {"citynight"}),
        ("a city at night", {"what": ["a city at night"]}, {"citynight"}),
        ("a dog on the sofa", {"what": ["a dog"], "where": ["on the sofa"]}, {"dogsofa"}),
        ("flowers at the market", {"what": ["flowers", "market"]}, {"flowermarket"}),
        ("birthday cakes", {"what": ["birthday cakes"]}, {"birthdaycake"}),
    ],
)
def test_a_picture_shows_every_word_asked_whatever_part_it_was_filed_under(
    lexicon: Lexicon, request_text: str, parts: dict[str, list[str]], groups: set[str]
) -> None:
    asked, _ = _ask(request_text, lexicon, **parts)

    assert _groups(asked) == groups
    assert asked.pool.verdict == "possible"


def test_two_things_never_shown_together_make_no_film_and_the_verdict_says_so(
    lexicon: Lexicon,
) -> None:
    asked, _ = _ask("horses on the beach", lexicon, what=["horses"], where=["on the beach"])

    assert (asked.pool.verdict, asked.pool.pictures) == ("not possible", ())
    assert "none of the 14 pictures of horses also show beach" in asked.pool.why


def test_a_time_of_day_no_caption_writes_filters_nothing_and_the_verdict_says_so(
    lexicon: Lexicon,
) -> None:
    asked, _ = _ask("a church at sunrise", lexicon, what=["a church"], when=["at sunrise"])

    assert _groups(asked) == {"church"}
    assert "sunrise filtered nothing" in asked.pool.why
    assert "these words filter nothing" in explain(asked)


def test_the_trace_says_the_night_is_looked_for(lexicon: Lexicon) -> None:
    asked, _ = _ask("a city at night", lexicon, what=["a city"], when=["at night"])

    trace = explain(asked)
    assert "these words filter nothing" not in trace
    assert "with night 14" in trace


def test_a_word_that_narrows_a_noun_the_captions_never_say_of_it_is_said_out_loud(
    lexicon: Lexicon,
) -> None:
    asked, _ = _ask("a mountain church", lexicon, what=["a mountain church"])

    assert _groups(asked) == {"church"}
    assert "mountain filtered nothing" in asked.pool.why


def test_where_the_camera_stood_is_not_looked_for(lexicon: Lexicon) -> None:
    asked, _ = _ask("the city from the church", lexicon, what=["the city from the church"])

    assert _groups(asked) == {"city", "citynight"}
    assert "church filtered nothing" in asked.pool.why


def test_a_trip_by_its_mountains_never_asks_a_caption_for_a_trip(lexicon: Lexicon) -> None:
    asked, _ = _ask("our mountain trip", lexicon, what=["our mountain trip"])

    assert _groups(asked) == {"mountain", "hiker", "hiking"}


def test_a_trip_dated_by_its_year_is_that_year_and_never_the_first_of_january(
    lexicon: Lexicon,
) -> None:
    opens = {
        "Give the date range": {"date_from": "2021-01-01", "date_to": None},
        "one single occasion": lambda schema: {
            "reason": "",
            "choice": next(
                o for o in schema["properties"]["choice"]["enum"] if o.startswith("one single")
            ),
        },
    }

    asked, _ = _ask("our trip 2021", lexicon, what=["our trip"], when=["2021"], answers=opens)

    assert (asked.translation.when.start, asked.translation.when.end) == (
        date(2021, 1, 1),
        date(2021, 12, 31),
    )
    assert _groups(asked) == {"away"}


def test_a_trip_with_nothing_else_to_show_is_the_pictures_away_from_home(lexicon: Lexicon) -> None:
    asked, _ = _ask("our trip", lexicon, what=["our trip"])

    assert asked.translation.where.scope == "trips"
    assert _groups(asked) == {"away"}


def test_whose_place_it_is_still_goes_to_the_homes(lexicon: Lexicon) -> None:
    home = {
        "Which of these\nplaces": lambda schema: {
            "reason": "",
            "choice": next(
                o for o in schema["properties"]["choice"]["enum"] if o.startswith("at home, where")
            ),
        }
    }
    asked, asker = _ask(
        "a dog on our sofa", lexicon, what=["a dog"], where=["on our sofa"], answers=home
    )

    assert asked.translation.where.scope == "home_at_time"
    assert _groups(asked) == {"dogsofa"}
    assert any("on our sofa" in prompt for prompt in asker.questions)


def test_each_coordinated_part_keeps_its_own_words(lexicon: Lexicon) -> None:
    both = {"must mainly show": {"reason": "", "choices": ["dogs", "horses"]}}

    asked, _ = _ask(
        "dogs on a sofa and horses", lexicon, what=["dogs on a sofa", "horses"], answers=both
    )

    assert _groups(asked) == {"dogsofa", "horse"}


def test_a_phrase_split_between_what_and_where_is_put_in_english_whole(lexicon: Lexicon) -> None:
    english = {"Translate the phrase": {"reason": "", "english": "flowers at the market"}}

    asked, asker = _ask(
        "bloemen op de markt", lexicon, what=["bloemen op"], where=["de markt"], answers=english
    )

    assert _groups(asked) == {"flowermarket"}
    assert sum("Translate the phrase" in prompt for prompt in asker.questions) == 1


def test_a_building_named_like_its_people_is_something_a_photo_shows(lexicon: Lexicon) -> None:
    assert not lexicon.is_human("church")
    assert lexicon.is_human("choir")


def test_an_act_is_shown_by_its_doer_and_its_verb(lexicon: Lexicon) -> None:
    asked, _ = _ask("mountain hikes", lexicon, what=["mountain hikes"])

    assert _groups(asked) == {"hiker", "hiking"}


def test_a_place_at_home_is_asked_of_the_homes_even_when_the_subject_took_its_words(
    lexicon: Lexicon,
) -> None:
    """ "La maison" was put in English with the snow, then dropped as the subject's own word."""
    answers = {
        "captions are written in English": {"reason": "", "english": "the dog at home"},
        "Which of these places does that mean": lambda schema: {
            "reason": "",
            "choice": next(
                o for o in schema["properties"]["choice"]["enum"] if o.startswith("at home, wh")
            ),
        },
    }

    asked, asker = _ask(
        "le chien à la maison",
        lexicon,
        what=["le chien"],
        where=["la maison"],
        answers=answers,
    )

    assert asked.translation.where.scope == "home_at_time"
    assert _groups(asked) == {"dog", "dogsofa"}
    assert any('"where_the_request_says": "at home"' in q for q in asker.questions)


_WITHIN = {"name": "winter", "taken": "within that season or month, of one year or of several"}


def _option(starts: str) -> Any:
    return lambda schema: {
        "reason": "",
        "choice": next(o for o in schema["properties"]["choice"]["enum"] if o.startswith(starts)),
    }


@pytest.mark.parametrize(
    ("request_text", "what", "when", "english"),
    [
        ("le chien cet hiver", "le chien", "cet hiver", "the dog this winter"),
        ("le chien en août", "le chien", "en août", "the dog in august"),
        ("der Hund im März", "der hund", "im märz", "dog in march"),
    ],
)
def test_a_word_already_read_as_the_date_is_never_the_subject(
    lexicon: Lexicon, request_text: str, what: str, when: str, english: str
) -> None:
    answers = {
        "captions are written in English": {"reason": "", "english": english},
        "Which season or month does": _WITHIN,
        "Which winter does it": _option("winter in general"),
    }

    asked, _ = _ask(request_text, lexicon, what=[what], when=[when], answers=answers)

    assert asked.translation.subject.heads == ("dog",)
    assert asked.translation.subject.beside.unsaid == ()
    assert _groups(asked) <= {"dog", "dogsofa"}


def test_a_month_alone_has_no_subject_and_a_function_word_is_none(lexicon: Lexicon) -> None:
    answers = {
        "captions are written in English": {"reason": "", "english": "photos in march"},
        "Which season or month does": _WITHIN,
        "Which winter does it": _option("winter in general"),
    }

    asked, _ = _ask("Fotos im März", lexicon, what=["fotos"], when=["im märz"], answers=answers)

    assert asked.translation.subject.words == ()
    assert len(_groups(asked)) > 3


def test_a_kind_of_food_is_no_other_name_for_another(lexicon: Lexicon) -> None:
    assert lexicon.is_another_kind("vase", "flower")
    assert lexicon.is_another_kind("apple", "strawberry")
    assert not lexicon.is_another_kind("kitten", "cat")


def test_our_garden_is_the_one_at_home_even_as_the_subject(lexicon: Lexicon) -> None:
    answers = {
        "Which of these places does that mean": _option("at home, wh"),
        # No caption of this library says "garden", so the reader is asked for its English.
        "captions are written in English": {"reason": "", "english": "our garden"},
    }

    asked, asker = _ask("our garden", lexicon, what=["our garden"], answers=answers)

    assert asked.translation.where.scope == "home_at_time"
    assert any('"where_the_request_says": "our garden"' in q for q in asker.questions)


def test_a_function_word_is_no_subject_whatever_part_holds_it(lexicon: Lexicon) -> None:
    asked, _ = _ask("the beach this last week", lexicon, what=["the beach this last"])

    assert asked.translation.subject.heads == ("beach",)
    assert asked.translation.subject.beside.unsaid == ()


def test_a_word_no_part_took_is_said_in_the_trace(lexicon: Lexicon) -> None:
    asked, _ = _ask("just a dog barking", lexicon, what=["a dog"])

    assert 'your words "barking" -> nothing (no part took them)' in explain(asked)
