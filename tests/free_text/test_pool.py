"""The pool: the pictures a request can be filmed from, filter by filter, with a verdict."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

from immich_memories.free_text.exclusions import LeftOut, read_left_out
from immich_memories.free_text.facts import LibraryFacts
from immich_memories.free_text.homes import Home
from immich_memories.free_text.lexicon import Lexicon
from immich_memories.free_text.library import LibraryPerson, LibraryPicture, LibraryView
from immich_memories.free_text.linking import Household, WhenLink, WhereLink, WhoLink
from immich_memories.free_text.pool import Translation, build_pool
from immich_memories.free_text.reading import Reading
from immich_memories.free_text.subject import Subject
from tests.free_text.banked import BankedAsker

NOBODY = Household({})


def _picture(asset_id: str, day: str = "2020-05-01", **fields: Any) -> LibraryPicture:
    taken_at = datetime.fromisoformat(day).replace(hour=12, tzinfo=UTC)
    fields.setdefault("media_kind", "photo")
    return LibraryPicture(asset_id=asset_id, taken_at=taken_at, **fields)


def _view(*pictures: LibraryPicture, **fields: Any) -> LibraryView:
    fields.setdefault("people", {})
    fields.setdefault("sharpness_line", None)
    return LibraryView(pictures=tuple(sorted(pictures, key=lambda p: p.taken_at)), **fields)


def _asked(request: str, *, main: tuple[str, ...] = (), **parts: Any) -> Translation:
    return Translation(
        reading=parts.pop("reading", Reading(request=request)),
        who=parts.pop("who", WhoLink()),
        when=parts.pop("when", WhenLink()),
        where=parts.pop("where", WhereLink()),
        facts=parts.pop("facts", LibraryFacts()),
        subject=parts.pop("subject", Subject(heads=main, words=main, main=main)),
        left_out=parts.pop("left_out", LeftOut()),
    )


def _cats(count: int, start: str = "2020-01-01") -> list[LibraryPicture]:
    first = date.fromisoformat(start)
    return [
        _picture(f"cat-{n}", str(first + timedelta(days=n)), caption="A black cat is sleeping")
        for n in range(count)
    ]


def _many() -> list[dict[str, str]]:
    # Banked answers to "one single occasion or many?": many, three times.
    return [{"reason": "banked", "choice": "many occasions"}] * 3


def _ids(pool: Any) -> set[str]:
    return {picture.asset_id for picture in pool.pictures}


def test_the_pool_is_the_dated_pictures_whose_caption_is_about_the_subject(
    lexicon: Lexicon,
) -> None:
    view = _view(
        *_cats(14),
        _picture("held", "2020-01-03", caption="A man holding a cat in a garden"),
        _picture("before", "2019-06-01", caption="A cat on a windowsill"),
    )
    asked = _asked(
        "our cat since 2020",
        main=("cat",),
        when=WhenLink(start=date(2020, 1, 1)),
    )

    # WHY: stands in for the model server, asked whether a cat is one occasion.
    pool = build_pool(asked, view, NOBODY, lexicon, BankedAsker(*_many()))

    assert _ids(pool) == {f"cat-{n}" for n in range(14)}
    assert [(step.name, step.kept) for step in pool.funnel] == [
        ("library", 16),
        ("when", 15),
        ("kind of picture", 15),
        ("subject", 14),
    ]
    assert pool.verdict == "possible"


def test_a_few_pictures_are_thin_and_none_is_not_possible_with_the_step_that_emptied_it(
    lexicon: Lexicon,
) -> None:
    # WHY: stands in for the model server, asked whether a cat is one occasion.
    one_cat = BankedAsker(*_many())
    few = build_pool(_asked("our cat", main=("cat",)), _view(*_cats(3)), NOBODY, lexicon, one_cat)
    # WHY: stands in for the model server, asked whether brunches are one occasion (no answer:
    # many) and whether "cat" (the captions' subject) is a brunch.
    no_other_name = BankedAsker(*[None] * 6, *[{"reason": "banked", "choices": []}] * 3)
    none = build_pool(
        _asked("brunches", main=("brunches",)), _view(*_cats(3)), NOBODY, lexicon, no_other_name
    )

    assert few.verdict == "thin"
    assert "3 pictures" in few.why
    assert none.verdict == "not possible"
    assert "subject" in none.why
    assert "brunches" in none.why


def _at(asset_id: str, when: str, **fields: Any) -> LibraryPicture:
    fields.setdefault("media_kind", "photo")
    return LibraryPicture(asset_id=asset_id, taken_at=datetime.fromisoformat(when), **fields)


def test_a_named_person_is_present_strictly_on_the_picture_their_face_is_recognised_on(
    lexicon: Lexicon,
) -> None:
    """A people condition is strict per picture (#1954): the back-of-head neighbour, taken
    minutes later in the same episode, is not kept just because it sits beside a match."""
    view = _view(
        _at("face", "2020-05-01T12:00+00:00", people=frozenset({"kid"})),
        _at("from-behind", "2020-05-01T13:15+00:00"),
        _at("hours-later", "2020-05-01T16:00+00:00"),
        _at("other-day", "2020-06-01T12:00+00:00", people=frozenset({"visitor"})),
    )
    asked = _asked("my son", who=WhoLink(present=("kid",), anchors=("kid",)))

    pool = build_pool(asked, view, NOBODY, lexicon, BankedAsker())

    assert _ids(pool) == {"face"}
    assert ("who", 1) in [(step.name, step.kept) for step in pool.funnel]


def test_several_named_people_keep_a_picture_holding_either_of_their_own_faces(
    lexicon: Lexicon,
) -> None:
    """Several named people read as "any of them", on their own picture, not combined."""
    view = _view(
        _at("kid-alone", "2020-05-01T12:00+00:00", people=frozenset({"kid"})),
        _at("visitor-alone", "2020-05-01T12:10+00:00", people=frozenset({"visitor"})),
        _at("nobody", "2020-05-01T12:20+00:00"),
    )
    asked = _asked("me and my son", who=WhoLink(present=("kid", "visitor"), anchors=("kid",)))

    pool = build_pool(asked, view, NOBODY, lexicon, BankedAsker())

    assert _ids(pool) == {"kid-alone", "visitor-alone"}


def test_a_face_counts_only_on_its_own_accounts_pictures(lexicon: Lexicon) -> None:
    """In a household run (#2044), a face held to one account never counts on another
    account's copy of the same person, the same rule `present_on_assets` already applies
    to a dated run."""
    view = _view(
        _at("primarys-own", "2020-05-01T12:00+00:00", people=frozenset({"kid"})),
        _at("partners-own", "2020-05-01T13:00+00:00", people=frozenset({"kid"})),
    )
    asked = _asked("my son", who=WhoLink(present=("kid",), anchors=("kid",)))

    pool = build_pool(
        asked,
        view,
        NOBODY,
        lexicon,
        BankedAsker(),
        face_accounts={"kid": "primary"},
        picture_accounts={"primarys-own": "primary", "partners-own": "partner"},
    )

    assert _ids(pool) == {"primarys-own"}


def test_company_needs_a_caption_naming_people_of_that_kind(lexicon: Lexicon) -> None:
    view = _view(
        _picture("kids", caption="Two children playing in a park"),
        _picture("kid", caption="A kid on a swing in a park"),
        _picture("friend", caption="A friend sitting on a bench in a park"),
        _picture("empty", caption="An empty park at dusk"),
    )
    children = _asked("at the park with kids", main=("park",), who=WhoLink(company="children"))
    people = _asked("the park with friends", main=("park",), who=WhoLink(company="people"))

    # WHY: stands in for the model server, asked whether a park is one occasion.
    with_kids = build_pool(children, view, NOBODY, lexicon, BankedAsker(*_many()))
    with_people = build_pool(people, view, NOBODY, lexicon, BankedAsker(*_many()))

    assert _ids(with_kids) == {"kids", "kid"}
    assert _ids(with_people) == {"kids", "kid", "friend"}
    assert with_kids.funnel[-1].name == "company"


def test_an_absent_people_request_drops_a_face_or_a_human_caption_subject(lexicon: Lexicon) -> None:
    # #2061: "no humans"/"sans humains" must drop any detected face box even without a
    # caption naming people, and a caption whose own subject is a person even with no face.
    view = _view(
        _picture("landscape", caption="A mountain under a clear sky"),
        _picture("detected-face", caption="A mountain under a clear sky", face_count=1),
        _picture("human-subject", caption="A woman standing by a lake"),
    )
    asked = _asked("landscapes, no humans", who=WhoLink(absent_company="people"))
    # WHY: stands in for the model server, asked what "no humans" leaves out of the film;
    # that is handled by `absent_company`, not the generic left-out phrase list.
    asker = BankedAsker(*[{"reason": "banked", "choices": []}] * 3)

    pool = build_pool(asked, view, NOBODY, lexicon, asker)

    assert _ids(pool) == {"landscape"}
    step = next(s for s in pool.funnel if s.name == "absent company")
    assert step.kept == 1
    # Bare, no "no" of its own (#2061 round 3): the brief's "must not show:" carries the
    # single negation; a phrase here with its own "no" would double it.
    assert pool.excluded == ("people",)


def test_an_absent_specific_company_kind_is_excluded_not_required(lexicon: Lexicon) -> None:
    # #2061: "sans les enfants"/"without kids" must exclude children, never require them.
    view = _view(
        _picture("adults", caption="Two adults walking on a beach"),
        _picture("kids", caption="Two children playing on a beach"),
    )
    asked = _asked("without kids", who=WhoLink(absent_company="children"))
    # WHY: stands in for the model server, asked what "without kids" leaves out of the film;
    # that is handled by `absent_company`, not the generic left-out phrase list.
    asker = BankedAsker(*[{"reason": "banked", "choices": []}] * 3)

    pool = build_pool(asked, view, NOBODY, lexicon, asker)

    assert _ids(pool) == {"adults"}


def test_only_the_performers_keeps_performer_captions_and_drops_the_audience(
    lexicon: Lexicon,
) -> None:
    # #2061: "only the performers" must keep performer-captioned pictures and exclude the
    # audience, without collapsing the kind into generic "people".
    view = _view(
        _picture("musician", caption="A musician playing a guitar on stage"),
        _picture("singer", caption="A singer performing into a microphone"),
        _picture("crowd", caption="A crowd watching a concert"),
        _picture("empty-stage", caption="An empty stage before the show"),
    )
    asked = _asked("only the performers", who=WhoLink(company="performers", company_only=True))

    pool = build_pool(asked, view, NOBODY, lexicon, BankedAsker())

    assert _ids(pool) == {"musician", "singer"}


def test_only_the_performers_covers_every_curated_role(lexicon: Lexicon) -> None:
    # #2061: drummer, guitarist, pianist, DJ, violinist, rapper, choir, orchestra kept;
    # "musica" (the event) must not be read as a performer.
    view = _view(
        _picture("drummer", caption="A drummer playing a drum kit"),
        _picture("guitarist", caption="A guitarist on stage"),
        _picture("pianist", caption="A pianist at a piano"),
        _picture("dj", caption="A DJ at the turntables"),
        _picture("violinist", caption="A violinist with a violin"),
        _picture("rapper", caption="A rapper at the microphone"),
        _picture("choir", caption="A choir singing together"),
        _picture("orchestra", caption="An orchestra on stage"),
        _picture("no-performer", caption="A festival poster with music written on it"),
    )
    asked = _asked("only the band", who=WhoLink(company="performers", company_only=True))

    pool = build_pool(asked, view, NOBODY, lexicon, BankedAsker())

    assert _ids(pool) == {
        "drummer",
        "guitarist",
        "pianist",
        "dj",
        "violinist",
        "rapper",
        "choir",
        "orchestra",
    }


def test_only_the_performers_still_keeps_a_performer_shot_with_the_crowd_visible(
    lexicon: Lexicon,
) -> None:
    # #2061 round 3 drew the line at "another kind in the caption drops it"; #2072 moved it:
    # a performer shot with the audience visible is still a performer shot -- only a shot
    # that is audience alone (no performer named) is left out.
    view = _view(
        _picture("musician-alone", caption="A musician playing a guitar on stage"),
        _picture("musician-and-crowd", caption="A musician playing to a cheering crowd"),
        _picture("audience-only", caption="A crowd watching a concert"),
    )
    asked = _asked("only the performers", who=WhoLink(company="performers", company_only=True))

    pool = build_pool(asked, view, NOBODY, lexicon, BankedAsker())

    assert _ids(pool) == {"musician-alone", "musician-and-crowd"}


def test_only_the_children_still_drops_a_caption_also_naming_an_adult(lexicon: Lexicon) -> None:
    # The #2072 exception is for performers + audience specifically; every other kind
    # keeps #2061 round 3's rule -- a caption naming a different kind is still left out.
    view = _view(
        _picture("kids-alone", caption="Two children playing in the garden"),
        _picture("kids-and-performer", caption="Two children watching a musician perform"),
    )
    asked = _asked("only the kids", who=WhoLink(company="children", company_only=True))

    pool = build_pool(asked, view, NOBODY, lexicon, BankedAsker())

    assert _ids(pool) == {"kids-alone"}


def test_performer_evidence_is_not_only_a_role_noun(lexicon: Lexicon) -> None:
    # #2061 round 3 (Case 30): "man and woman singing into microphones" has no performer
    # noun at all; what they are doing, and the prop, are still performer evidence.
    view = _view(
        _picture("singing", caption="A man and a woman singing into microphones"),
        _picture("audience-only", caption="A crowd watching a concert"),
    )
    asked = _asked("only the performers", who=WhoLink(company="performers", company_only=True))

    pool = build_pool(asked, view, NOBODY, lexicon, BankedAsker())

    assert _ids(pool) == {"singing"}


def test_absent_people_never_drops_an_ordinary_landscape_word(lexicon: Lexicon) -> None:
    # #2061: a curated person-noun list, not "any WordNet person sense" -- ordinary nouns
    # that are not about people at all must survive an "absent people" request.
    view = _view(
        _picture("lush", caption="A lush green field in the countryside"),
        _picture("village", caption="A white house in a modern village"),
        _picture("hiker", caption="A tiny hiker on a distant ridge"),
    )
    asked = _asked("landscapes, no humans", who=WhoLink(absent_company="people"))
    asker = BankedAsker(*[{"reason": "banked", "choices": []}] * 3)

    pool = build_pool(asked, view, NOBODY, lexicon, asker)

    # Strict is correct: a captioned person, however small, is still a person.
    assert _ids(pool) == {"lush", "village"}


def test_a_negated_named_person_is_excluded_strictly_per_picture(lexicon: Lexicon) -> None:
    view = _view(
        _at("without-cy", "2020-05-01T12:00+00:00", people=frozenset()),
        _at("with-cy", "2020-05-01T13:00+00:00", people=frozenset({"cy"})),
    )
    asked = _asked("without Cy", who=WhoLink(absent_present=("cy",)))
    # WHY: stands in for the model server, asked what "without Cy" leaves out of the film;
    # that is handled by `absent_present`, not the generic left-out phrase list.
    asker = BankedAsker(*[{"reason": "banked", "choices": []}] * 3)

    pool = build_pool(asked, view, NOBODY, lexicon, asker)

    assert _ids(pool) == {"without-cy"}
    assert "absent who" in [step.name for step in pool.funnel]


OLD_HOME = Home(50.0, 4.0, since=None, until=date(2020, 1, 1))
NEW_HOME = Home(51.0, 5.0, since=date(2020, 1, 1), until=None)
MOVED = Household({}, homes=(OLD_HOME, NEW_HOME))


def _where(scope: str, home: Home | None = None) -> Translation:
    return _asked("somewhere", where=WhereLink(scope=scope, home=home))


def _places() -> LibraryView:
    return _view(
        _picture("old-house", "2019-05-01", latitude=50.0005, longitude=4.0),
        _picture("old-town", "2019-05-02", latitude=50.05, longitude=4.0),
        _picture("new-house", "2021-05-01", latitude=51.0005, longitude=5.0),
        _picture("old-house-later", "2021-05-02", latitude=50.0005, longitude=4.0),
        _picture("no-gps", "2021-05-03"),
        _picture("trip-1", "2021-07-01", latitude=52.0, longitude=5.0),
        _picture("trip-2", "2021-07-02", latitude=52.0, longitude=5.0),
        _picture("trip-3", "2021-07-03", latitude=52.0, longitude=5.0),
    )


def test_where_keeps_the_pictures_taken_in_its_place_and_no_gps_is_no_evidence_of_elsewhere(
    lexicon: Lexicon,
) -> None:
    def where(scope: str, home: Home | None = None) -> set[str]:
        return _ids(build_pool(_where(scope, home), _places(), MOVED, lexicon, BankedAsker()))

    assert where("home", OLD_HOME) == {"old-house", "old-house-later", "no-gps"}
    assert where("home_at_time") == {"old-house", "new-house", "no-gps"}
    assert where("near_home") == {"old-house", "old-town", "new-house", "no-gps"}
    assert where("trips") == {"trip-1", "trip-2", "trip-3"}
    assert where("anywhere") == {p.asset_id for p in _places().pictures}


def test_away_from_home_without_a_known_home_cannot_be_told_and_says_so(
    lexicon: Lexicon,
) -> None:
    pool = build_pool(_where("trips"), _places(), NOBODY, lexicon, BankedAsker())

    assert pool.verdict == "not possible"
    assert "no home" in pool.why


def test_the_place_names_a_request_says_replace_its_where_and_screens_are_left_out(
    lexicon: Lexicon,
) -> None:
    view = _view(
        _picture("there", country="Examplia", picture_kind="photograph"),
        _picture("there-video", country="Examplia", media_kind="video"),
        _picture("there-screen", country="Examplia", picture_kind="screenshot_from_computer"),
        _picture("elsewhere", country="Otherland"),
    )
    facts = LibraryFacts(places=(("country", "Examplia"),))
    asked = _asked("examplia", facts=facts, where=WhereLink(scope="near_home"))

    pool = build_pool(asked, view, MOVED, lexicon, BankedAsker())

    assert _ids(pool) == {"there", "there-video"}
    assert [step.name for step in pool.funnel] == ["library", "place names", "kind of picture"]


def test_a_named_kind_of_picture_and_the_sharpness_line_filter_mechanically(
    lexicon: Lexicon,
) -> None:
    view = _view(
        _picture("screen", picture_kind="screenshot_from_computer"),
        _picture("photo", picture_kind="photograph", sharpness=2.0),
        _picture("soft", picture_kind="photograph", sharpness=0.5),
        _picture("unmeasured", picture_kind="photograph"),
        sharpness_line=1.0,
    )
    screens = _asked("screenshots", facts=LibraryFacts(picture_kinds=("screenshots",)))
    blurry = _asked("blurry", facts=LibraryFacts(sharpness="below", sharpness_line=1.0))

    assert _ids(build_pool(screens, view, NOBODY, lexicon, BankedAsker())) == {"screen"}
    assert _ids(build_pool(blurry, view, NOBODY, lexicon, BankedAsker())) == {"soft"}


def test_first_and_last_pictures_of_each_frequent_person_are_the_whole_pool(
    lexicon: Lexicon,
) -> None:
    pat, sam = frozenset({"pat"}), frozenset({"sam"})
    view = _view(
        _picture("pat-first", "2019-01-01", people=pat),
        _picture("pat-screen", "2018-01-01", people=pat, picture_kind="screenshot_from_manual"),
        _picture("both", "2019-06-01", people=pat | sam),
        _picture("sam-last", "2020-01-01", people=sam, caption="A man on a bench"),
        people={
            "pat": LibraryPerson("pat", "Pat Example", None, None),
            "sam": LibraryPerson("sam", "Sam Example", "son", date(2018, 5, 1)),
        },
    )
    firsts = LibraryFacts(people=("pat", "sam"), extreme="first")
    faces = LibraryFacts(people=("sam",))

    first = build_pool(_asked("first", facts=firsts), view, NOBODY, lexicon, BankedAsker())
    anyone = build_pool(_asked("sam", facts=faces), view, NOBODY, lexicon, BankedAsker())

    assert _ids(first) == {"pat-first", "both"}
    assert first.verdict == "possible"
    assert _ids(anyone) == {"both", "sam-last"}


def test_the_farthest_trip_is_the_pool_whatever_the_subject(lexicon: Lexicon) -> None:
    far = [
        _picture(f"far-{n}", f"2021-08-0{n}", latitude=45.0, longitude=5.0, caption="A beach")
        for n in range(1, 4)
    ]
    view = _view(*_places().pictures, *far)
    asked = _asked("farthest", main=("cat",), facts=LibraryFacts(extreme="farthest"))

    pool = build_pool(asked, view, MOVED, lexicon, BankedAsker())
    unknown = build_pool(asked, view, NOBODY, lexicon, BankedAsker())

    assert _ids(pool) == {"far-1", "far-2", "far-3"}
    assert "subject" not in [step.name for step in pool.funnel]
    assert unknown.verdict == "not possible"


def _picks(*choices: str) -> dict[str, Any]:
    return {"reason": "banked", "choices": list(choices)}


def test_only_what_follows_a_negation_can_be_left_out_and_the_request_keeps_its_own_subject(
    lexicon: Lexicon,
) -> None:
    view = _view(
        *[_picture(f"car-{n}", caption="A blue car parked on a street") for n in range(3)],
        _picture("toy", caption="A red toy car on a rug"),
        _picture("bike", caption="A motorcycle parked by a wall"),
    )
    subject = Subject(heads=("cars",), words=("cars",), main=("car",), extent=("motorcycle",))
    request = "the cars I drove, no toy cars or motorcycles"
    # WHY: stands in for the model server; two of three answers leave out both phrases.
    asker = BankedAsker(
        _picks("toy cars", "motorcycles"), _picks("toy cars", "motorcycles"), _picks("toy cars")
    )
    gone = read_left_out(request, WhoLink(), NOBODY, lexicon, asker)

    pool = build_pool(
        _asked(request, subject=subject, left_out=gone), view, NOBODY, lexicon, BankedAsker()
    )
    plain = build_pool(
        _asked("the cars I drove", subject=subject), view, NOBODY, lexicon, BankedAsker()
    )

    assert _ids(pool) == {"car-0", "car-1", "car-2"}
    offered = asker.questions[0][1]["properties"]["choices"]["items"]["enum"]
    assert "toy cars" in offered
    assert "the cars" not in offered
    assert _ids(plain) == {"car-0", "car-1", "car-2", "toy", "bike"}


def test_other_names_for_the_subject_carry_its_stated_quality(lexicon: Lexicon) -> None:
    def said(caption: str, count: int) -> list[LibraryPicture]:
        return [_picture(f"{caption}-{n}", caption=caption) for n in range(count)]

    view = _view(
        *said("A black kitten is playing with yarn", 3),
        *said("A black cat is sleeping", 2),
        *said("A black puss on a sofa", 1),
        *said("A white kitten on a rug", 1),
        *said("A dog is running on a beach", 3),
        *said("A woman is reading a book", 3),
    )
    subject = Subject(heads=("cat",), words=("cat",), main=("black cat",))
    # WHY: stands in for the model server; only kitten gets two votes as another name.
    asker = BankedAsker(*_many(), _picks("kitten"), _picks("kitten", "dog"), _picks("kitten"))

    pool = build_pool(_asked("our black cat", subject=subject), view, NOBODY, lexicon, asker)

    assert {p.caption for p in pool.pictures} == {
        "A black kitten is playing with yarn",
        "A black cat is sleeping",
        "A black puss on a sofa",
    }
    offered = asker.questions[3][1]["properties"]["choices"]["items"]["enum"]
    assert sorted(offered) == ["dog", "kitten"]


def _choice(option: str) -> dict[str, str]:
    return {"reason": "banked", "choice": option}


def test_one_particular_place_at_home_needs_gps_and_any_of_a_kind_does_not(
    lexicon: Lexicon,
) -> None:
    house = "A house with a red door and a garden"
    view = _view(
        _picture("ours", "2021-05-01", latitude=51.0005, longitude=5.0, caption=house),
        _picture("no-gps", "2021-05-02", caption=house),
        _picture("elsewhere", "2021-05-03", latitude=45.0, longitude=5.0, caption=house),
    )
    request = "the evolution of our house"
    ours = _asked(
        request,
        reading=Reading(request=request, what=("the evolution of our house",)),
        subject=Subject(heads=("house",), words=("house",), main=("house",)),
        where=WhereLink(scope="home_at_time"),
    )
    houses = _asked(
        "houses at home",
        reading=Reading(request="houses at home", what=("houses",)),
        subject=Subject(heads=("houses",), words=("houses",), main=("houses",), kind="a place"),
        where=WhereLink(scope="home_at_time"),
    )
    # WHY: stands in for the model server; every answer says the house is a place.
    asker = BankedAsker(*[_choice("a place")] * 3, *_many())

    one = build_pool(ours, view, MOVED, lexicon, asker)
    any_kind = build_pool(houses, view, MOVED, lexicon, BankedAsker())

    assert _ids(one) == {"ours"}
    assert _ids(any_kind) == {"ours", "no-gps"}


class _Printed:
    """Pictures whose printed text holds a word, as Immich's OCR search would answer."""

    def __init__(self, **found: frozenset[str]) -> None:
        self.found = found
        self.asked: list[str] = []

    def pictures_reading(self, text: str) -> frozenset[str]:
        self.asked.append(text)
        return self.found.get(text, frozenset())


def test_printed_text_vouches_for_its_episode_and_the_subject_is_read_inside_it(
    lexicon: Lexicon,
) -> None:
    view = _view(
        _at("jersey", "2020-05-01T10:00+00:00", caption="A jersey on a hanger"),
        _at("riding", "2020-05-01T10:30+00:00", caption="A group of cyclists riding"),
        _at("lunch", "2020-05-01T10:45+00:00", caption="A plate of food on a table"),
        _at("other-ride", "2020-05-04T10:00+00:00", caption="A cyclist on a road"),
    )
    request = "the wheelers club rides"
    rides = Subject(heads=("rides",), words=("rides", "cyclist"), main=("cyclist",))
    asked = _asked(request, subject=rides)
    # WHY: stands in for Immich's OCR search, a read of the server's text index.
    printed = _Printed(wheelers=frozenset({"jersey"}))
    # WHY: stands in for the model server; two of three answers say the club name is printed.
    # "rides" is the subject's own noun, so it is never even offered to this vote.
    asker = BankedAsker(_picks("wheelers"), _picks("wheelers", "club"), _picks())
    nowhere = _Printed()
    # WHY: as above, for a library where no picture reads the name.
    again = BankedAsker(_picks("wheelers"), _picks("wheelers"), _picks("wheelers"))

    pool = build_pool(asked, view, NOBODY, lexicon, asker, printed=printed)
    lost = build_pool(asked, view, NOBODY, lexicon, again, printed=nowhere)

    assert _ids(pool) == {"jersey", "riding"}
    assert printed.asked == ["wheelers"]
    assert lost.verdict == "not possible"
    assert "wheelers" in lost.why


def _wedding() -> LibraryView:
    us, pat = frozenset({"me", "pat"}), frozenset({"pat"})
    toast = "A bride and groom at a wedding"
    return _view(
        _picture("ours-1", "2016-06-04", caption=toast, people=us),
        _picture("ours-2", "2016-06-04", caption=toast, people=us),
        _picture("ours-cake", "2016-06-04", caption="A cake on a table"),
        *[_picture(f"guest-{n}", "2018-09-01", caption=toast, people=pat) for n in range(5)],
        people={
            "me": LibraryPerson("me", "Alex Example", None, None),
            "pat": LibraryPerson("pat", "Pat Example", "partner", None),
        },
    )


def test_an_undated_occasion_is_the_day_its_pictures_show_its_people_together(
    lexicon: Lexicon,
) -> None:
    wedding = Subject(heads=("wedding",), words=("wedding",), main=("wedding",))
    ours = _asked("our wedding", subject=wedding, who=WhoLink(anchors=("me", "pat")))
    # WHY: stands in for the model server; every answer says one single occasion.
    asker = BankedAsker(*[_choice("one single occasion")] * 3)

    pool = build_pool(ours, _wedding(), NOBODY, lexicon, asker)

    assert pool.day == date(2016, 6, 4)
    assert _ids(pool) == {"ours-1", "ours-2", "ours-cake"}
    assert pool.verdict == "possible"


def test_an_occasion_no_day_shows_together_is_not_possible_with_what_was_found(
    lexicon: Lexicon,
) -> None:
    wedding = Subject(heads=("wedding",), words=("wedding",), main=("wedding",))
    theirs = _asked("our wedding", subject=wedding, who=WhoLink(anchors=("me", "sam")))
    # WHY: stands in for the model server; every answer says one single occasion.
    asker = BankedAsker(*[_choice("one single occasion")] * 3)

    pool = build_pool(theirs, _wedding(), NOBODY, lexicon, asker)

    assert pool.verdict == "not possible"
    assert pool.day is None
    assert "2018-09-01" in pool.why


def test_snowy_days_selects_snow_instead_of_every_caption_about_a_day(lexicon):
    from immich_memories.free_text.subject import build_subject

    reading = Reading(request="snowy days", what=("snowy days",))
    view = _view(
        *[
            _picture(f"snow-{n}", caption="Snow covers the ground on a quiet day")
            for n in range(14)
        ],
        _picture("beach", caption="A sunny day at the beach"),
    )
    # WHY: the model selects the WordNet noun offered by the real subject extraction.
    asker = BankedAsker(*[{"reason": "snow is the subject", "choices": ["snow"]}] * 3)
    subject = build_subject(reading, NOBODY, [p.caption for p in view.pictures], lexicon, asker)
    # WHY: the pool asks the model about occasions and possible subject synonyms.
    pool = build_pool(
        _asked(reading.request, reading=reading, subject=subject),
        view,
        NOBODY,
        lexicon,
        BankedAsker(*_many(), *[{"reason": "no other subject", "choices": []}] * 3),
    )
    assert subject.main == ("snow",)
    assert _ids(pool) == {f"snow-{n}" for n in range(14)}


def test_the_snow_selects_a_caption_that_says_snowy(lexicon):
    """#2140: the request says the noun, the caption says its adjective form."""
    from immich_memories.free_text.subject import build_subject

    reading = Reading(request="the snow", what=("the snow",))
    view = _view(
        *[_picture(f"snowy-{n}", caption="A snowy street at dusk") for n in range(14)],
        _picture("beach", caption="A sunny day at the beach"),
    )
    # WHY: the model picks the main subject among the words WordNet offers.
    asker = BankedAsker(*[{"reason": "snow is the subject", "choices": ["snow"]}] * 3)
    subject = build_subject(reading, NOBODY, [p.caption for p in view.pictures], lexicon, asker)
    # WHY: the pool asks the model about occasions and possible subject synonyms.
    pool = build_pool(
        _asked(reading.request, reading=reading, subject=subject),
        view,
        NOBODY,
        lexicon,
        BankedAsker(*_many(), *[{"reason": "no other subject", "choices": []}] * 3),
    )

    assert "snowy" in subject.extent
    assert _ids(pool) == {f"snowy-{n}" for n in range(14)}
