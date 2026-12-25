"""Someone the request names is found in any language, or said to be unknown: never anyone."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest

from immich_memories.free_text.lexicon import Lexicon
from immich_memories.free_text.library import LibraryPerson, LibraryPicture, LibraryView
from immich_memories.free_text.linking import Household, WhoLink
from immich_memories.free_text.people import link_who
from immich_memories.free_text.translate import Ask, translate
from tests.free_text.banked import BankedAsker, QuestionAsker

ADA = LibraryPerson("p-ada", "Ada Example", None, date(1990, 6, 15))
BO = LibraryPerson("p-bo", "Bo Example", "partner", date(1991, 2, 1))
CY = LibraryPerson("p-cy", "Cy Example", "son", date(2020, 3, 10))
EMA = LibraryPerson("p-ema", "Ema Sample", "mother", None)
GUS = LibraryPerson("p-gus", "Gus Sample", "grandfather", None)
PEOPLE = {person.person_id: person for person in (ADA, BO, CY, EMA, GUS)}
HOUSEHOLD = Household(PEOPLE, "p-ada")


def _who(request: str, span: str, lexicon: Lexicon, english: str = "", **kwargs: Any) -> WhoLink:
    # WHY: stands in for the model server, which puts words for people in English once;
    # with no English given, asking at all fails the test.
    asker = BankedAsker(*([{"english": english}] if english else []))
    return link_who(request, (span,), HOUSEHOLD, lexicon, asker, **kwargs)


@pytest.mark.parametrize(
    ("request_text", "span", "english", "person"),
    [
        ("mon fils à la plage", "mon fils", "my son", "p-cy"),
        ("min son på stranden", "min son", "my son", "p-cy"),
        ("meine Frau im Garten", "meine frau", "my wife", "p-bo"),
        ("moja mama", "moja mama", "my mother", "p-ema"),
        ("opa am See", "opa", "grandpa", "p-gus"),
        ("息子と海", "息子と海", "my son and the sea", "p-cy"),
    ],
)
def test_a_role_in_another_language_finds_who_it_finds_in_english(
    lexicon: Lexicon, request_text: str, span: str, english: str, person: str
) -> None:
    who = _who(request_text, span, lexicon, english)

    assert (who.present, who.unplaced) == ((person,), ())


def test_a_role_in_english_asks_nothing(lexicon: Lexicon) -> None:
    assert _who("my son at the beach", "my son", lexicon).present == ("p-cy",)
    assert _who("grandpa and the dog", "grandpa", lexicon).present == ("p-gus",)


def test_someone_asked_away_in_another_language_is_excluded_by_their_face(
    lexicon: Lexicon,
) -> None:
    who = _who("der Garten ohne meine Frau", "ohne meine frau", lexicon, "my wife")

    assert (who.present, who.absent_present) == ((), ("p-bo",))


@pytest.mark.parametrize(
    ("request_text", "span", "english", "why"),
    [
        ("unsere Tochter", "unsere tochter", "our daughter", "has the role daughter"),
        ("my daughter", "my daughter", "", "has the role daughter"),
        ("our neighbour", "our neighbour", "", "has the role neighbour"),
        ("oma", "oma", "grandma", "has the role grandma"),
        ("Zelda at the lake", "zelda", "zelda", "is called Zelda"),
    ],
)
def test_someone_nobody_can_place_is_said_never_dropped(
    lexicon: Lexicon, request_text: str, span: str, english: str, why: str
) -> None:
    who = _who(request_text, span, lexicon, english)

    assert who.nobody
    assert who.unplaced == (f"nobody in your people {why}",)


def test_one_known_and_one_unknown_person_films_the_known_one_and_says_so(
    lexicon: Lexicon,
) -> None:
    who = _who("my son and my daughter", "my son and my daughter", lexicon)

    assert (who.present, who.nobody) == (("p-cy",), False)
    assert who.unplaced == ("nobody in your people has the role daughter",)


def test_a_plural_of_a_role_is_everyone_who_has_it(lexicon: Lexicon) -> None:
    twin = LibraryPerson("p-di", "Di Example", "son", None)
    household = Household({**PEOPLE, twin.person_id: twin}, "p-ada")

    who = link_who("my sons", ("my sons",), household, lexicon, BankedAsker())

    assert who.present == ("p-cy", "p-di")


def test_a_mother_in_law_is_not_a_mother(lexicon: Lexicon) -> None:
    who = _who("my mother-in-law", "my mother in law", lexicon)

    assert who.present == ()
    assert who.unplaced == ("nobody in your people has the role mother-in-law",)


def test_a_name_the_request_also_uses_elsewhere_is_looked_for_there(lexicon: Lexicon) -> None:
    who = _who("photos of Zelva", "zelva", lexicon, "zelva", elsewhere={"photos", "of", "zelva"})

    assert not who.nobody
    assert who.unproven == ("nobody in your people is called Zelva",)


def test_people_who_are_no_one_of_yours_must_be_in_the_caption(lexicon: Lexicon) -> None:
    assert _who("hikers in the forest", "hikers", lexicon).described == ("hiker",)


def test_in_another_language_i_is_no_word_for_the_owner(lexicon: Lexicon) -> None:
    who = _who("min mamma i köket", "min mamma", lexicon, "my mother")

    assert who.present == ("p-ema",)
    # "My mother" says whose mother: the owner need not be in her pictures.
    assert who.only_whose == ("p-ada",)


def _library() -> LibraryView:
    start = datetime(2024, 1, 1, 12, tzinfo=UTC)
    captions = (("A dog on a sofa", "p-cy"), ("A garden", "p-bo"), ("A cake on a table", None))
    pictures = [
        LibraryPicture(
            f"{caption.split()[1]}-{n}",
            start + timedelta(days=20 * n + at),
            "photo",
            caption=caption,
            people=frozenset({person} if person else ()),
            face_count=int(person is not None),
        )
        for at, (caption, person) in enumerate(captions)
        for n in range(14)
    ]
    return LibraryView(tuple(sorted(pictures, key=lambda p: p.taken_at)), PEOPLE, None, "p-ada")


def _ask(request: str, lexicon: Lexicon, *, who: list[str], **answers: Any) -> Ask:
    bank = {
        "Split the owner's request": {"who": who, "when": [], "where": [], "what": []},
        "Give the date range": {"date_from": None, "date_to": None},
        **answers,
    }
    # WHY: stands in for the model server answering the translation's questions.
    asker = QuestionAsker(bank)
    return translate(request, _library(), HOUSEHOLD, lexicon, asker, today=date(2026, 1, 1))


def test_the_film_of_a_role_in_another_language_is_only_that_person(lexicon: Lexicon) -> None:
    asked = _ask(
        "mon fils", lexicon, who=["mon fils"], **{"Say who the phrase": {"english": "my son"}}
    )

    assert {picture.asset_id for picture in asked.pool.pictures} == {f"dog-{n}" for n in range(14)}


def test_someone_nobody_can_place_makes_no_film_and_the_verdict_names_them(
    lexicon: Lexicon,
) -> None:
    asked = _ask(
        "unsere Tochter",
        lexicon,
        who=["unsere tochter"],
        **{"Say who the phrase": {"english": "our daughter"}},
    )

    assert (asked.pool.verdict, asked.pool.pictures) == ("not possible", ())
    assert "nobody in your people has the role daughter" in asked.pool.why


def test_the_family_is_company_and_never_one_relative(lexicon: Lexicon) -> None:
    """Two people registered as "family": the model used to pick one of them."""
    aunts = {f"p-{n}": LibraryPerson(f"p-{n}", f"Name{n} Sample", "family", None) for n in range(2)}

    who = link_who("just the family", ("the family",), Household(aunts), lexicon, BankedAsker())

    assert (who.present, who.company) == ((), "people")
