"""What a request leaves out holds on every route to a film: the pool, one occasion's day, a
dated day, a computed selection, a place."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

import pytest

from immich_memories.free_text.handoff import CatalogueEvent, Film, film_for
from immich_memories.free_text.lexicon import Lexicon
from immich_memories.free_text.library import LibraryPerson, LibraryPicture, LibraryView
from immich_memories.free_text.linking import Household, WhoLink
from immich_memories.free_text.people import link_who
from immich_memories.free_text.trace import explain
from immich_memories.free_text.translate import Ask, translate
from tests.free_text.banked import QuestionAsker

ADA = LibraryPerson("p-ada", "Ada Example", None, date(1990, 6, 15))
BO = LibraryPerson("p-bo", "Bo Example", "partner", date(1991, 2, 1))
CY = LibraryPerson("p-cy", "Cy Example", "son", date(2020, 3, 10))
DI = LibraryPerson("p-di", "Di Sample", "friend", None)
PEOPLE = {person.person_id: person for person in (ADA, BO, CY, DI)}
HOUSEHOLD = Household(PEOPLE, "p-ada")

_LEFT_OUT = "name what the owner asks to leave out"
_ONE = {"reason": "banked", "choice": "one single occasion"}


def _picture(asset_id: str, day: str, caption: str, *people: str, **fields: Any) -> LibraryPicture:
    taken_at = datetime.fromisoformat(day).replace(hour=12, tzinfo=UTC)
    fields.setdefault("media_kind", "photo")
    fields.setdefault("face_count", len(people))
    return LibraryPicture(asset_id, taken_at, caption=caption, people=frozenset(people), **fields)


def _asked(
    request: str,
    what: list[str],
    lexicon: Lexicon,
    *pictures: LibraryPicture,
    who: list[str] | None = None,
    gone: list[str] | None = None,
    dated: str | None = None,
    **answers: Any,
) -> tuple[Ask, Film, QuestionAsker]:
    # WHY: stands in for the model server answering the translation's questions.
    asker = QuestionAsker(
        {
            "Split the owner's request": {
                "who": who or [],
                "when": [],
                "where": [],
                "what": what,
            },
            "Give the date range": {"date_from": dated, "date_to": dated},
            _LEFT_OUT: {"reason": "banked", "choices": gone or []},
            "one single occasion": _ONE,
            "name the main subject itself too": {"reason": "banked", "choices": []},
            "would be written on something": {"reason": "banked", "choices": []},
            **answers,
        }
    )
    view = LibraryView(
        pictures=tuple(sorted(pictures, key=lambda picture: picture.taken_at)),
        people=PEOPLE,
        sharpness_line=0.3,
        owner_id="p-ada",
    )
    asked = translate(request, view, HOUSEHOLD, lexicon, asker, today=date(2026, 9, 1))
    events = [CatalogueEvent("ev", "a party")]
    return asked, film_for(asked, asker, events_on=lambda _day: events), asker


def test_one_occasions_day_leaves_out_the_person_the_request_names(lexicon: Lexicon) -> None:
    """The special day films its day whole, so with someone left out the pool is the film. The
    reader filed the name under what the photos show: it is read all the same."""
    asked, film, _ = _asked(
        "the party without Di",
        ["the party without di"],
        lexicon,
        _picture("cake", "2024-05-04", "A cake at a party", "p-bo"),
        _picture("toast", "2024-05-04", "A toast at a party", "p-bo", "p-di"),
        _picture("table", "2024-05-04", "A table in a garden"),
    )

    assert (film.route, set(film.asset_ids)) == ("pool", {"cake", "table"})
    assert film.excluded_person_ids == ("p-di",)
    assert "a special day is filmed whole" in explain(asked, film=film).splitlines()[-1]


def test_the_same_occasion_with_nothing_left_out_is_still_the_special_day(lexicon: Lexicon) -> None:
    _, film, _ = _asked(
        "the party",
        ["the party"],
        lexicon,
        _picture("cake", "2024-05-04", "A cake at a party", "p-bo"),
        _picture("toast", "2024-05-04", "A toast at a party", "p-di"),
    )

    assert (film.route, film.day) == ("special_day", date(2024, 5, 4))


def test_a_birth_left_without_someone_is_that_day_without_them(lexicon: Lexicon) -> None:
    """No caption says "birth": the dated day is the film, and the pool can leave Bo out."""
    _, film, _ = _asked(
        "the birthday of my son without Bo",
        ["the birthday"],
        lexicon,
        _picture("cot", "2020-03-10", "A newborn in a cot", "p-cy"),
        _picture("held", "2020-03-10", "A woman holding a newborn", "p-cy", "p-bo"),
        _picture("later", "2021-03-10", "A child in a garden", "p-cy"),
        who=["my son"],
        dated="2020-03-10",
        **{"captions are written in English": {"reason": "banked", "english": "the birthday"}},
    )

    assert (film.route, film.asset_ids) == ("pool", ("cot",))


@pytest.mark.parametrize(
    ("request_text", "what", "gone", "english"),
    [
        ("the park without the dog", "the park without the dog", "dog", None),
        ("le parc sans les voitures", "le parc sans les voitures", "voitures", "cars"),
        ("der Park ohne Autos", "der park ohne autos", "autos", "cars"),
    ],
)
def test_a_thing_asked_away_is_left_out_and_never_the_subject(
    lexicon: Lexicon, request_text: str, what: str, gone: str, english: str | None
) -> None:
    def put_in_english(_schema: Any) -> dict[str, str]:
        # The phrase left out is asked first, then the subject without it.
        said.append(english if not said and english else "the park")
        return {"reason": "banked", "english": said[-1]}

    said: list[str] = []
    asked, film, _ = _asked(
        request_text,
        [what],
        lexicon,
        *[_picture(f"swing-{n}", f"202{n}-05-02", "A swing in a park") for n in range(1, 4)],
        _picture("dog", "2024-05-02", "A dog in a park"),
        _picture("car", "2024-05-02", "A car next to a park"),
        gone=[gone],
        **{"captions are written in English": put_in_english},
    )

    assert asked.translation.subject.main == ("park",)
    assert film.route == "pool"
    assert ("dog" if gone == "dog" else "car") not in film.asset_ids
    assert {"swing-1", "swing-2", "swing-3"} <= set(film.asset_ids)
    assert film.excluded == ((english or gone),)


def test_a_place_a_kind_of_picture_and_a_quality_asked_away_are_left_out_not_required(
    lexicon: Lexicon,
) -> None:
    pictures = (
        _picture("kept", "2024-05-04", "A dog in a park", city="Homeburg", sharpness=0.9),
        _picture("away", "2024-05-05", "A dog in a park", city="Northvale", sharpness=0.9),
        _picture("clip", "2024-05-06", "A dog in a park", media_kind="video", sharpness=0.9),
        _picture("soft", "2024-05-07", "A dog in a park", sharpness=0.1),
    )

    def left(request: str, gone: str) -> set[str]:
        # A town is no dictionary word: the reader is asked for its English, and keeps it.
        english = {"captions are written in English": {"reason": "banked", "english": gone}}
        _, film, _ = _asked(request, ["dogs"], lexicon, *pictures, gone=[gone], **english)
        return set(film.asset_ids)

    assert left("dogs, except Northvale", "northvale") == {"kept", "clip", "soft"}
    assert left("dogs, no videos", "videos") == {"kept", "away", "soft"}
    assert left("dogs, not blurry", "blurry") == {"kept", "away", "clip"}


def test_a_request_that_only_leaves_out_reads_captions_first(lexicon: Lexicon) -> None:
    """Nothing but a caption shows a car: an unread picture is prepared before it is trusted."""
    prepared = []
    view = LibraryView((_picture("car", "2024-05-04", "A car"),), PEOPLE, None, "p-ada")
    asker = QuestionAsker(
        {
            "Split the owner's request": {"who": [], "when": [], "where": [], "what": ["no cars"]},
            _LEFT_OUT: {"reason": "banked", "choices": ["cars"]},
            "would be written on something": {"reason": "banked", "choices": []},
        }
    )

    def prepare(when: Any, _place: Any) -> Any:
        prepared.append(when)
        return view, {}, {}

    asked = translate(
        "no cars", view, HOUSEHOLD, lexicon, asker, today=date(2026, 9, 1), prepare_window=prepare
    )

    assert len(prepared) == 1
    assert asked.pool.verdict == "not possible"


def _who(request: str, lexicon: Lexicon, *spans: str) -> WhoLink:
    # WHY: stands in for the model server, which only puts "notre" in English; any other
    # question fails the test.
    asker = QuestionAsker({"Say who the phrase means": {"english": "our"}})
    return link_who(request, spans, HOUSEHOLD, lexicon, asker)


@pytest.mark.parametrize(
    ("request_text", "spans", "absent"),
    [
        ("our wedding without Di", (), ("p-di",)),
        ("notre mariage sans Di", ("notre",), ("p-di",)),
        ("unser Sommer ohne meine Di", (), ("p-di",)),
        ("the garden without Bo and Di", ("bo and di",), ("p-bo", "p-di")),
        ("the garden without Bo and without Di", (), ("p-bo", "p-di")),
        # The name belongs to the wedding, not to the negation.
        ("no cars at Di's wedding", (), ()),
        ("not only Di", (), ()),
        ("not without Di", (), ()),
        ("the garden without rain, Di on the swing", ("di",), ()),
    ],
)
def test_a_name_right_after_a_negation_is_asked_away_wherever_the_reader_filed_it(
    lexicon: Lexicon, request_text: str, spans: tuple[str, ...], absent: tuple[str, ...]
) -> None:
    who = _who(request_text, lexicon, *spans)

    assert set(who.absent_present) == set(absent)
    assert not set(who.present) & set(absent)


def test_a_person_asked_away_by_role_takes_no_one_else_along(lexicon: Lexicon) -> None:
    _, film, asker = _asked(
        "the park without my son",
        ["the park"],
        lexicon,
        _picture("son", "2024-05-04", "A child in a park", "p-cy"),
        _picture("other", "2024-05-04", "Two children in a park"),
        who=["my son"],
    )

    assert film.asset_ids == ("other",)
    assert not any(_LEFT_OUT in " ".join(asked.split()) for asked in asker.questions)


def _by_the_lake(
    request: str, when: list[str], lexicon: Lexicon, **answers: Any
) -> tuple[Ask, Film, list[str]]:
    pictures = (
        *(_picture(f"summer-{y}", f"{y}-07-02", "Boats on a lake") for y in (2021, 2022, 2023)),
        _picture("bathers", "2022-07-03", "People swimming in a lake"),
        *(_picture(f"winter-{y}", f"{y}-01-10", "Ice on a lake") for y in (2021, 2022, 2023)),
    )
    # WHY: stands in for the model server answering the translation's questions.
    asker = QuestionAsker(
        {
            "Split the owner's request": {
                "who": [],
                "when": when,
                "where": [],
                "what": ["the lake"],
            },
            _LEFT_OUT: {"reason": "banked", "choices": ["winter"]},
            "one single occasion": {"reason": "banked", "choice": "many occasions"},
            "name the main subject itself too": {"reason": "banked", "choices": []},
            "would be written on something": {"reason": "banked", "choices": []},
            **answers,
        }
    )
    view = LibraryView(pictures, PEOPLE, None, "p-ada")
    asked = translate(request, view, HOUSEHOLD, lexicon, asker, today=date(2026, 9, 1))
    return asked, film_for(asked, asker, events_on=lambda _day: []), asker.questions


def _general(schema: Any) -> dict[str, str]:
    options = schema["properties"]["choice"]["enum"]
    return {"reason": "banked", "choice": next(o for o in options if "any year" in o)}


def test_a_season_of_every_year_keeps_its_days_and_leaves_people_out(lexicon: Lexicon) -> None:
    summer = {
        "Which season or month does": {
            "name": "summer",
            "taken": "within that season or month, of one year or of several",
        },
        "Which summer does it": _general,
    }

    asked, film, _ = _by_the_lake(
        "the lake in summer, nobody in it", ["in summer"], lexicon, **summer
    )

    assert asked.translation.when.said() == "21 June to 22 September of every year"
    assert set(film.asset_ids) == {"summer-2021", "summer-2022", "summer-2023"}
    assert film.excluded == ("people",)


def test_a_time_nobody_can_date_makes_no_film_whatever_is_left_out(lexicon: Lexicon) -> None:
    undated = {
        "Which season or month does": {
            "name": "none",
            "taken": "within that season or month, of one year or of several",
        },
        "Give the date range": {"date_from": None, "date_to": None},
        "gave no dates": lambda schema: {
            "reason": "banked",
            "choice": next(
                o for o in schema["properties"]["choice"]["enum"] if o.startswith("a particular")
            ),
        },
    }

    asked, film, _ = _by_the_lake(
        "the lake the day before the storm, without people",
        ["the day before the storm"],
        lexicon,
        **undated,
    )

    assert asked.translation.when.unread == "the day before the storm"
    assert (film.route, film.asset_ids) == ("none", ())


def test_a_season_left_out_is_no_time_to_look_in_and_its_days_go(lexicon: Lexicon) -> None:
    """Its words reach no question about dates: read as time, "not in winter" is only winter."""
    asked, film, questions = _by_the_lake("the lake, not in winter", ["in winter"], lexicon)

    assert not asked.translation.when.dated
    assert not asked.translation.when.unread
    assert set(film.asset_ids) == {"summer-2021", "summer-2022", "summer-2023", "bathers"}
    assert not any("season or month" in q or "gave no dates" in q for q in questions)


def test_the_photos_nobody_is_in_are_not_left_out_themselves(lexicon: Lexicon) -> None:
    asked, film, _ = _asked(
        "the park, no humans on the pictures",
        ["the park"],
        lexicon,
        *(_picture(f"empty-{n}", f"2024-0{n}-04", "A bench in a park") for n in range(1, 6)),
        _picture("busy", "2024-05-09", "A man in a park", face_count=1),
        gone=["pictures"],
        **{"captions are written in English": {"reason": "banked", "english": "pictures"}},
    )

    assert asked.translation.left_out.phrases == ()
    assert set(film.asset_ids) == {f"empty-{n}" for n in range(1, 6)}


@pytest.mark.parametrize(
    ("request_text", "what", "gone", "english"),
    [
        ("the park without anyone", "the park", None, None),
        ("le parc, pas de monde", "le parc", "de monde", "no people"),
        ("der Park ohne jemanden", "der park", "jemanden", "anyone"),
        ("parken utan folk", "parken", "folk", "people"),
        ("park bez nikogo", "park", None, None),
    ],
)
def test_every_way_of_saying_nobody_checks_the_faces(
    lexicon: Lexicon, request_text: str, what: str, gone: str | None, english: str | None
) -> None:
    """A face the caption does not mention is somebody, whatever words asked them away."""
    asked, film, _ = _asked(
        request_text,
        [what],
        lexicon,
        *(_picture(f"empty-{n}", f"2024-0{n}-04", "A bench in a park") for n in range(1, 6)),
        _picture("busy", "2024-05-09", "A bench in a park", face_count=1),
        gone=[gone] if gone else [],
        **{
            f'"phrase": "{gone}"': {"reason": "banked", "english": english},
            "captions are written in English": {"reason": "banked", "english": "the park"},
        },
    )

    assert asked.translation.who.absent_company == "people"
    assert set(film.asset_ids) == {f"empty-{n}" for n in range(1, 6)}


@pytest.mark.parametrize(
    ("request_text", "what", "gone", "english"),
    [
        ("the park, no children", "the park", None, None),
        ("the park without kids", "the park", None, None),
        ("the park, no babies", "the park", "babies", "babies"),
        ("der Park, keine Kinder", "der park", None, None),
        ("le parc sans bébés", "le parc", "bébés", "babies"),
    ],
)
def test_children_left_out_are_known_by_their_faces_and_their_age_that_day(
    lexicon: Lexicon, request_text: str, what: str, gone: str | None, english: str | None
) -> None:
    """A caption says "a woman on a bench" and forgets the child beside her: the face knows."""
    asked, film, _ = _asked(
        request_text,
        [what],
        lexicon,
        *(_picture(f"bo-{n}", f"2024-0{n}-04", "A bench in a park", "p-bo") for n in range(1, 5)),
        _picture("withcy", "2024-05-04", "A bench in a park", "p-bo", "p-cy"),
        _picture("boy", "2024-05-05", "A boy in a park"),
        _picture("grown", "2039-05-04", "A bench in a park", "p-cy"),
        gone=[gone] if gone else [],
        **{
            f'"phrase": "{gone}"': {"reason": "banked", "english": english},
            "captions are written in English": {"reason": "banked", "english": "the park"},
        },
    )

    assert asked.translation.who.absent_company == "children"
    assert set(film.asset_ids) == {"bo-1", "bo-2", "bo-3", "bo-4", "grown"}
    assert film.excluded == ("children",)
    assert "a child that day" in explain(asked)


def test_a_grown_man_the_household_calls_son_is_no_child(lexicon: Lexicon) -> None:
    son = LibraryPerson("p-cy", "Cy Example", "son", date(1980, 3, 10))
    pictures = (_picture("grown", "2024-05-04", "A bench in a park", "p-cy"),)
    view = LibraryView(pictures, {son.person_id: son}, None)
    # WHY: stands in for the model server answering the translation's questions.
    asker = QuestionAsker(
        {
            "Split the owner's request": {"who": [], "when": [], "where": [], "what": ["park"]},
            _LEFT_OUT: {"reason": "banked", "choices": []},
            "one single occasion": {"reason": "banked", "choice": "many occasions"},
            "name the main subject itself too": {"reason": "banked", "choices": []},
        }
    )

    asked = translate(
        "the park, no children",
        view,
        Household(view.people),
        lexicon,
        asker,
        today=date(2026, 9, 1),
    )

    assert [picture.asset_id for picture in asked.pool.pictures] == ["grown"]
