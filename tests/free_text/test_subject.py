"""The subject: what the photos show, read from the request's what-spans by grammar and WordNet."""

from __future__ import annotations

import pytest

from immich_memories.free_text.lexicon import Lexicon
from immich_memories.free_text.library import LibraryPerson
from immich_memories.free_text.linking import Household
from immich_memories.free_text.reading import Reading
from immich_memories.free_text.subject import build_subject, subject_words
from tests.free_text.banked import BankedAsker

NOBODY = Household({})


def _reading(request: str, *, who: tuple[str, ...] = (), what: tuple[str, ...] = ()) -> Reading:
    return Reading(request=request, who=who, what=what)


def test_the_head_noun_of_each_coordinated_part_skipping_words_for_the_picture(
    lexicon: Lexicon,
) -> None:
    cat = subject_words(
        _reading("pictures of our cat", what=("pictures of our cat",)), NOBODY, lexicon
    )
    both = subject_words(
        _reading("beaches and pools", what=("beaches and pools",)), NOBODY, lexicon
    )

    assert cat.heads == ("cat",)
    assert both.heads == ("beaches", "pools")


def test_people_and_a_trailing_time_phrase_are_never_the_subject(lexicon: Lexicon) -> None:
    rose = LibraryPerson("p-rose", "Rose Example", "daughter", None)
    household = Household({"p-rose": rose})

    eyes = subject_words(
        _reading("closed eyes along the years", what=("closed eyes along the years",)),
        household,
        lexicon,
    )
    friends = subject_words(
        _reading("the beach with friends", who=("friends",), what=("the beach with friends",)),
        household,
        lexicon,
    )
    named = subject_words(
        _reading("rose and the dog", what=("rose and the dog",)), household, lexicon
    )

    assert eyes.heads == ("eyes",)
    assert friends.heads == ("beach",)
    assert named.heads == ("dog",)


@pytest.mark.parametrize(
    "phrase,head",
    [
        ("the skyline from the bridge", "skyline"),
        ("the lighthouse near the harbour", "lighthouse"),
        ("a bridge over the lake", "bridge"),
        ("the lake in autumn 2022", "lake"),
    ],
)
def test_the_head_noun_comes_before_its_prepositional_phrase(
    lexicon: Lexicon, phrase: str, head: str
) -> None:
    found = subject_words(_reading(phrase, what=(phrase,)), NOBODY, lexicon)

    assert found.heads == (head,)


@pytest.mark.parametrize(
    "phrase,head",
    [
        ("the harbour at dusk", "harbour"),
        ("autumn lake", "lake"),
        ("the lake autumn 2022", "lake"),
    ],
)
def test_a_time_word_is_never_the_head_while_the_part_names_a_thing(
    lexicon: Lexicon, phrase: str, head: str
) -> None:
    """A season or a time of day says when (dates prove it), not what the photos show."""
    found = subject_words(_reading(phrase, what=(phrase,)), NOBODY, lexicon)

    assert found.heads == (head,)


@pytest.mark.parametrize(
    "phrase,head",
    [
        ("a walk in the forest", "forest"),
        ("a rainy day at the lake", "lake"),
        ("photos of the harbour at dusk", "harbour"),
        ("kids at the lake", "lake"),
    ],
)
def test_a_container_picture_or_people_phrase_passes_the_head_on(
    lexicon: Lexicon, phrase: str, head: str
) -> None:
    found = subject_words(_reading(phrase, what=(phrase,)), NOBODY, lexicon)

    assert found.heads == (head,)


def test_an_activity_adds_the_nouns_wordnet_forms_from_it(lexicon: Lexicon) -> None:
    hiking = subject_words(
        _reading("me hiking along the years", who=("me",), what=("hiking",)), NOBODY, lexicon
    )
    partying = subject_words(_reading("partying", what=("partying",)), NOBODY, lexicon)

    assert hiking.heads == ("hiking",)
    assert hiking.words == ("hiking", "hike", "hiker")
    assert partying.heads == ("partying",)
    assert "party" in partying.words


def test_the_thing_made_is_the_subject_of_its_making(lexicon: Lexicon) -> None:
    bread = subject_words(
        _reading("bread making along the years", what=("bread making",)), NOBODY, lexicon
    )

    assert (bread.heads, bread.words) == (("bread",), ("bread",))


def _picks(*words: str) -> dict[str, object]:
    return {"reason": "", "choices": list(words)}


def test_the_model_votes_the_main_subject_among_the_subject_words(lexicon: Lexicon) -> None:
    reading = _reading("beaches and pools", what=("beaches and pools",))
    # WHY: stands in for the model server; two of three answers pick beaches only.
    asker = BankedAsker(_picks("beaches"), _picks("beaches", "pools"), _picks("beaches"))

    subject = build_subject(reading, NOBODY, (), lexicon, asker)

    assert subject.heads == ("beaches", "pools")
    assert subject.main == ("beaches",)
    assert subject.votes == {"beaches": 3, "pools": 1}
    assert "beaches 3/3" in subject.reasons[-1].rule


def test_nothing_kept_of_the_models_pick_falls_back_to_the_requests_own_words(
    lexicon: Lexicon,
) -> None:
    reading = _reading("beaches and pools", what=("beaches and pools",))
    # WHY: stands in for the model server; no option gets two votes.
    asker = BankedAsker(_picks("beaches"), _picks("pools"), _picks())

    subject = build_subject(reading, NOBODY, (), lexicon, asker)

    assert subject.main == ("beaches", "pools")
    assert "your own subject words" in subject.reasons[-1].outcome


def test_one_subject_word_is_not_put_to_a_vote(lexicon: Lexicon) -> None:
    reading = _reading("pictures of our cat", what=("pictures of our cat",))

    # WHY: stands in for the model server; an empty bank fails any question asked.
    subject = build_subject(reading, NOBODY, (), lexicon, BankedAsker())

    assert subject.main == ("cat",)


def _choice(word: str) -> dict[str, object]:
    return {"reason": "", "choice": word}


def test_its_own_parts_and_kinds_the_captions_use_count_as_the_subject(lexicon: Lexicon) -> None:
    reading = _reading("our house", what=("our house",))
    captions = ("A kitchen with a table", "a kitchen at night", "A cottage", "a cottage by a lake")
    # WHY: stands in for the model server; every answer picks the house.
    asker = BankedAsker(_picks("house"), _picks("house"), _picks("house"))

    subject = build_subject(reading, NOBODY, captions, lexicon, asker)

    assert subject.main == ("house",)
    assert set(subject.extent) == {"kitchen", "cottage"}
    assert subject.relatives == {"kitchen": "part of house", "cottage": "kind of house"}


def test_an_inherited_part_counts_only_for_a_place(lexicon: Lexicon) -> None:
    house = _reading("our house", what=("our house",))
    bicycles = _reading("our bicycles", what=("our bicycles",))
    walls = ("a white wall", "a wall with a clock")
    wheels = ("a wheel in the mud", "a wheel")
    # WHY: stands in for the model server; the main subject, then what kind of subject it is.
    at_home = BankedAsker(*[_picks("house")] * 3, *[_choice("a place")] * 3)
    # WHY: stands in for the model server; the same two questions for the bicycles.
    riding = BankedAsker(*[_picks("bicycles")] * 3, *[_choice("a thing")] * 3)

    place = build_subject(house, NOBODY, walls, lexicon, at_home)
    thing = build_subject(bicycles, NOBODY, wheels, lexicon, riding)

    assert place.kind == "a place"
    assert place.extent == ("wall",)
    assert place.relatives["wall"] == "part of any building (a house is one)"
    assert thing.extent == ()
    assert thing.also == ("wheel",)


def test_a_word_for_people_the_request_does_not_say_is_never_offered(lexicon: Lexicon) -> None:
    reading = _reading("our team", what=("our team",))
    captions = ("a player kicks a ball", "a player on a field")

    # WHY: stands in for the model server; an empty bank fails any question asked.
    subject = build_subject(reading, NOBODY, captions, lexicon, BankedAsker())

    assert subject.main == ("team",)
    assert "player" not in subject.relatives


def test_a_stated_quality_stays_when_it_narrows_and_the_captions_say_it(lexicon: Lexicon) -> None:
    cat = _reading("our cat, black cat", what=("our cat", "black cat"))
    eyes = _reading("closed eyes along the years", what=("closed eyes along the years",))
    cats = ("a black cat asleep", "A black cat on a sofa", "black cat by a window")
    closed = ("a woman with eyes closed", "a baby, eyes closed", "eyes closed in the sun")
    # WHY: stands in for the model server; the quality narrows which ones belong, 3 of 3.
    narrows = [_choice("it narrows which ones belong")] * 3

    black = build_subject(cat, NOBODY, cats, lexicon, BankedAsker(*narrows))
    shut = build_subject(eyes, NOBODY, closed, lexicon, BankedAsker(*narrows))

    assert black.main == ("black cat",)
    assert shut.main == ("closed eyes",)


def test_a_quality_every_one_has_anyway_is_dropped(lexicon: Lexicon) -> None:
    reading = _reading("a lifetime of live concerts", what=("live concerts",))
    captions = ("a live concert", "live concert crowd", "a band at a live concert")
    # WHY: stands in for the model server; every concert the request means is live, 3 of 3.
    asker = BankedAsker(*[_choice("every one the request means has it anyway")] * 3)

    subject = build_subject(reading, NOBODY, captions, lexicon, asker)

    assert subject.main == ("concerts",)
    assert "has it anyway" in subject.reasons[-1].rule


def test_a_quality_the_captions_never_say_or_a_noun_before_the_head_asks_nothing(
    lexicon: Lexicon,
) -> None:
    cat = _reading("black cat", what=("black cat",))
    apps = _reading("sport apps", what=("sport apps",))

    # WHY: stands in for the model server; an empty bank fails any question asked.
    black = build_subject(cat, NOBODY, ("a cat",), lexicon, BankedAsker())
    # WHY: stands in for the model server; an empty bank fails any question asked.
    sport = build_subject(
        apps, NOBODY, ("sport apps", "sport apps", "sport apps"), lexicon, BankedAsker()
    )

    assert black.main == ("cat",)
    assert sport.main == ("apps",)


def test_the_doer_of_an_asked_activity_may_be_the_main_subject(lexicon: Lexicon) -> None:
    reading = _reading("me hiking along the years", who=("me",), what=("hiking",))
    # WHY: stands in for the model server; every answer picks the hiker.
    asker = BankedAsker(*[_picks("hiker")] * 3)

    subject = build_subject(reading, NOBODY, (), lexicon, asker)

    assert subject.main == ("hiker",)
    assert set(subject.also) == {"hiking", "hike"}


@pytest.mark.parametrize(
    "phrase,noun",
    [
        ("rainy weekends", "rain"),
        ("sunny mornings", "sunniness"),
        ("foggy walks", "fog"),
    ],
)
def test_generic_containers_take_their_subject_from_the_modifier(lexicon, phrase, noun):
    found = subject_words(_reading(phrase, what=(phrase,)), NOBODY, lexicon)
    adjective, container = phrase.split()
    assert found.heads == (adjective,)
    assert noun in found.words
    assert container not in found.words
    assert any("modifier" in reason.rule and container in reason.rule for reason in found.reasons)


def test_concrete_heads_and_unmodified_containers_keep_their_meaning(lexicon):
    for phrase, expected in (("black cat", "cat"), ("walks", "walks"), ("weekends", "weekends")):
        found = subject_words(_reading(phrase, what=(phrase,)), NOBODY, lexicon)
        assert found.words == (expected,)
    found = subject_words(_reading("rainy pictures", what=("rainy pictures",)), NOBODY, lexicon)
    assert found.heads == ("rainy",)
    assert "rain" in found.words


@pytest.mark.parametrize("quality", ["sharp", "fuzzy", "blurry"])
def test_picture_quality_does_not_promote_an_adjectives_noun_sense(tmp_path, quality):
    from immich_memories.free_text.lexicon import load_wordnet
    from tests.free_text.wordnet_corpus import write_corpus

    corpus = tmp_path / "wordnet.zip"
    # WordNet really gives best a noun sense as well as an adjective sense.
    lexicon = load_wordnet(
        corpus,
        sha256=write_corpus(
            corpus,
            {
                "best": ("noun.act", "adj.all"),
                quality: ("adj.all",),
                "otter": ("noun.animal",),
            },
        ),
    )
    text = f"best {quality} pictures"
    assert subject_words(_reading(text, what=(text,)), NOBODY, lexicon).words == ()
    concrete = f"best {quality} otter pictures"
    assert subject_words(_reading(concrete, what=(concrete,)), NOBODY, lexicon).heads == ("otter",)


def test_a_negation_word_left_after_the_people_are_taken_out_is_never_the_subject(
    lexicon: Lexicon,
) -> None:
    """#2137: "landscapes without people" left the reading's what-span as "landscapes without"."""
    without = subject_words(
        _reading(
            "landscapes without people",
            who=("people",),
            what=("landscapes without",),
        ),
        NOBODY,
        lexicon,
    )
    sans = subject_words(
        _reading("paysages sans gens", who=("gens",), what=("paysages sans",)), NOBODY, lexicon
    )

    assert without.heads == ("landscapes",)
    assert sans.heads == ("paysages",)


def test_a_people_word_in_the_what_span_is_never_the_subject_head(lexicon: Lexicon) -> None:
    """#2724: the reading files "landscapes without people" under what, with who empty."""
    cases = {
        "landscapes without people": "landscapes",
        "landscapes with no people": "landscapes",
        "paysages sans gens": "paysages",
        "Landschaften ohne Menschen": "landschaften",
    }
    for text, head in cases.items():
        what_only = subject_words(_reading(text, what=(text,)), NOBODY, lexicon)
        who_span = subject_words(
            _reading(text, who=(text.split()[-1],), what=(text,)), NOBODY, lexicon
        )
        assert what_only.heads == (head,), text
        assert who_span.heads == (head,), text


def test_a_people_word_is_never_the_subject_head_without_a_negation(lexicon: Lexicon) -> None:
    """#2724: "kids at the beach" filed under what alone still has the beach as its subject."""
    cases = {
        "beach with kids": "beach",
        "mountains with people": "mountains",
        "snow with friends": "snow",
        "gens en montagne": "montagne",
    }
    for text, head in cases.items():
        what_only = subject_words(_reading(text, what=(text,)), NOBODY, lexicon)
        assert what_only.heads == (head,), text


def _english(phrase: str) -> dict[str, object]:
    return {"reason": "", "english": phrase}


HARBOUR = ("Boats moored in a harbour at sunset", "A harbour wall and a lighthouse")


def test_a_phrase_in_another_language_takes_its_head_from_the_readers_english(
    lexicon: Lexicon,
) -> None:
    """#3199: the English grammar read a French article as the head. A what-phrase with words
    no caption writes is put in English by the reader once, then the grammar reads that."""
    reading = _reading("le port au coucher du soleil", what=("le port au coucher du soleil",))
    # WHY: stands in for the model server; one answer, the whole phrase in English.
    asker = BankedAsker(_english("the harbour at sunset"))

    subject = build_subject(reading, NOBODY, HARBOUR, lexicon, asker)

    assert subject.heads == ("harbour",)
    assert subject.main == ("harbour",)
    assert {"le", "port", "coucher", "soleil"} <= set(subject.written)
    assert len(asker.questions) == 1
    assert "the harbour at sunset" in " ".join(reason.outcome for reason in subject.reasons)


def test_a_phrase_whose_words_the_captions_write_is_not_put_to_the_reader(
    lexicon: Lexicon,
) -> None:
    reading = _reading("the harbour at sunset", what=("the harbour at sunset",))

    # WHY: stands in for the model server; an empty bank fails any question asked.
    subject = build_subject(reading, NOBODY, HARBOUR, lexicon, BankedAsker())

    assert (subject.heads, subject.written) == (("harbour",), ())


def test_no_english_answer_keeps_the_phrase_as_written(lexicon: Lexicon) -> None:
    reading = _reading("ein Hafen", what=("ein hafen",))
    # WHY: stands in for the model server; both tries come back cut off.
    asker = BankedAsker(None, None)

    subject = build_subject(reading, NOBODY, HARBOUR, lexicon, asker)

    assert (subject.heads, subject.written) == (("hafen",), ())
