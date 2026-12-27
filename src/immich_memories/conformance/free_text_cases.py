"""Small synthetic requests through the production free-text questions and votes."""

from datetime import date
from functools import partial

from immich_memories.config.models.llm import LLMConfig
from immich_memories.conformance.runtime import Case
from immich_memories.free_text.calendar import PARTICULAR, YearlyDays, meaning_of_undated
from immich_memories.free_text.exclusions import left_out
from immich_memories.free_text.facts import LibraryFacts
from immich_memories.free_text.handoff import CatalogueEvent, film_for
from immich_memories.free_text.library import LibraryPerson
from immich_memories.free_text.linking import (
    Household,
    WhenLink,
    WhereLink,
    WhoLink,
    link_when,
    link_where,
)
from immich_memories.free_text.pool import Pool, Translation
from immich_memories.free_text.pool_questions import lasts_one_day, printed_words
from immich_memories.free_text.reading import Reading, WireAsker, read_request
from immich_memories.free_text.subject import Subject, english_phrase, subject_kind
from immich_memories.free_text.translate import Ask

_COMMON = frozenset({"free_text.reading:WireAsker.ask", "free_text.reading:ask_again_if_cut"})


def kind(llm: LLMConfig) -> str:
    answer, votes = subject_kind("photos of cats", ("cat",), WireAsker(llm))
    assert answer == "an animal" and votes[answer] >= 2, "cats were not identified as animals"
    return "majority identifies cats as animals"


def subject_in_english(llm: LLMConfig) -> str:
    answer = english_phrase(
        "les gâteaux d'anniversaire en 2030", "les gâteaux d'anniversaire", WireAsker(llm)
    )
    assert answer and "cake" in answer, "the French subject was not put in English"
    return "puts les gâteaux d'anniversaire in English with cakes"


def request_reading(llm: LLMConfig) -> str:
    answer = read_request("cats in 2030", WireAsker(llm))
    assert "cats" in " ".join(answer.what), "request reading dropped the cats"
    assert "2030" in " ".join(answer.when), "request reading dropped the year"
    return "keeps cats as subject and 2030 as time"


def calendar_dates(llm: LLMConfig) -> str:
    answer = link_when(
        "cats on 4 July 2030",
        ("4 July 2030",),
        WhoLink(),
        Household({}),
        WireAsker(llm),
        today=date(2031, 1, 1),
    )
    assert (answer.start, answer.end) == (date(2030, 7, 4), date(2030, 7, 4)), "wrong day"
    return "dates one written day"


def written_year(llm: LLMConfig) -> str:
    answer = link_when(
        "cats since 2029",
        ("2029",),
        WhoLink(),
        Household({}),
        WireAsker(llm),
        today=date(2031, 1, 1),
    )
    assert (answer.start, answer.end) == (date(2029, 1, 1), None), "since a year was not read"
    return "a year after since stays open"


def photos_from_a_year(llm: LLMConfig) -> str:
    answer = link_when(
        "cakes from 2029",
        ("2029",),
        WhoLink(),
        Household({}),
        WireAsker(llm),
        today=date(2031, 1, 1),
    )
    assert (answer.start, answer.end) == (date(2029, 1, 1), date(2029, 12, 31)), "not closed"
    return "photos from a year are that year's"


def season_of_every_year(llm: LLMConfig) -> str:
    answer = link_when(
        "the lake in summer",
        ("in summer",),
        WhoLink(),
        Household({}),
        WireAsker(llm),
        today=date(2030, 12, 25),
    )
    assert answer.yearly == YearlyDays((6, 21), (9, 22)) and answer.start is answer.end is None, (
        "wrong season"
    )
    return "a season with no year is its days in every year"


def undated_words(llm: LLMConfig) -> str:
    meaning, votes = meaning_of_undated(
        "hikes the day before the storm", ("the day before the storm",), WireAsker(llm)
    )
    assert meaning == PARTICULAR and votes >= 2, "a particular time was read as any time"
    return "a time nothing can date is not any time"


def age_range(llm: LLMConfig) -> str:
    owner = LibraryPerson("owner", "Avery Example", "owner", date(2000, 1, 1))
    answer = link_when(
        "me at age five",
        ("age five",),
        WhoLink(anchors=("owner",)),
        Household({"owner": owner}, "owner"),
        WireAsker(llm),
        today=date(2030, 1, 1),
    )
    assert (answer.start, answer.end) == (date(2005, 1, 1), date(2005, 12, 31)), "wrong age bounds"
    return "age five maps to the fixture person's fifth year"


def exclusions(llm: LLMConfig) -> str:
    words, _reason = left_out("cars without toy cars", WireAsker(llm))
    assert any("toy" in word for word in words), "exclusion did not preserve the toy qualifier"
    assert "cars" not in words, "exclusion would remove every car"
    return "excludes toy cars without excluding all cars"


def printed(llm: LLMConfig) -> str:
    words, _reason = printed_words(
        "cyclists with VELO printed on their jerseys", (), Subject(), WireAsker(llm)
    )
    assert "velo" in words and "jerseys" not in words, "did not isolate the printed word VELO"
    return "selects VELO for OCR matching"


def place_scope(llm: LLMConfig) -> str:
    answer = link_where(
        "photos from our trips", ("from our trips",), (), Household({}), WireAsker(llm)
    )
    assert answer.scope == "trips", "travel request did not select the trips scope"
    return "travel request selects trips rather than anywhere"


def film_handoff(llm: LLMConfig) -> str:
    day = date(2030, 6, 1)
    translation = Translation(
        Reading("our wedding on June 1, 2030"),
        WhoLink(),
        WhenLink(start=day, end=day),
        WhereLink(),
        LibraryFacts(),
        Subject(),
    )
    answer = film_for(
        Ask(translation, Pool((), (), "possible", "fixture", one_occasion=True)),
        WireAsker(llm),
        events_on=lambda _: (
            CatalogueEvent("market", "A visit to a market"),
            CatalogueEvent("wedding", "A wedding ceremony"),
        ),
    )
    assert (answer.route, answer.day, answer.event_id) == ("special_day", day, "wedding"), (
        "wrong occasion handoff"
    )
    return "routes the one-day wedding to its catalogue event"


def one_day_occasion(llm: LLMConfig) -> str:
    lasted, _why = lasts_one_day("the birth of our son", date(2030, 6, 1), WireAsker(llm))
    assert lasted, "a birth dated by the people file was not read as one day"
    return "reads a birth as an occasion of one day"


def free_text_cases(llm: LLMConfig) -> tuple[Case, ...]:
    return (
        Case(
            "free-text film handoff",
            partial(film_handoff, llm),
            _COMMON | {"free_text.handoff:_special_day"},
        ),
        Case(
            "free-text one-day occasion",
            partial(one_day_occasion, llm),
            _COMMON | {"free_text.pool_questions:lasts_one_day", "free_text.reading:choose"},
        ),
        Case(
            "free-text place scope",
            partial(place_scope, llm),
            _COMMON | {"free_text.linking:link_where", "free_text.reading:choose"},
        ),
        Case(
            "free-text printed words",
            partial(printed, llm),
            _COMMON
            | {"free_text.pool_questions:printed_words", "free_text.reading:choose_several"},
        ),
        Case(
            "free-text exclusions",
            partial(exclusions, llm),
            _COMMON | {"free_text.exclusions:left_out", "free_text.reading:choose_several"},
        ),
        Case("free-text age range", partial(age_range, llm), _COMMON | {"free_text.linking:_age"}),
        Case(
            "free-text calendar dates",
            partial(calendar_dates, llm),
            _COMMON | {"free_text.linking:_dates"},
        ),
        Case(
            "free-text written year",
            partial(written_year, llm),
            _COMMON | {"free_text.calendar:_year_span"},
        ),
        Case(
            "free-text photos from a year",
            partial(photos_from_a_year, llm),
            _COMMON | {"free_text.calendar:_since", "free_text.reading:choose"},
        ),
        Case(
            "free-text season",
            partial(season_of_every_year, llm),
            _COMMON
            | {
                "free_text.calendar:_name",
                "free_text.calendar:_which",
                "free_text.reading:choose",
            },
        ),
        Case(
            "free-text undated words",
            partial(undated_words, llm),
            _COMMON | {"free_text.calendar:meaning_of_undated", "free_text.reading:choose"},
        ),
        Case(
            "free-text subject in English",
            partial(subject_in_english, llm),
            _COMMON | {"free_text.subject:english_phrase"},
        ),
        Case(
            "free-text request reading",
            partial(request_reading, llm),
            _COMMON | {"free_text.reading:read_request"},
        ),
        Case(
            "free-text subject kind",
            partial(kind, llm),
            _COMMON
            | {
                "free_text.subject:subject_kind",
                "free_text.reading:choose",
            },
        ),
    )
