"""The pinned WordNet corpus, read through nltk from the file `models fetch` writes."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from immich_memories.free_text.lexicon import WordNetLexicon, WordNetUnavailable, load_wordnet
from tests.free_text.wordnet_corpus import Sense, write_corpus


def test_a_plural_reads_as_its_noun_and_answers_its_first_sense(tmp_path: Path) -> None:
    corpus = tmp_path / "wordnet.zip"
    digest = write_corpus(corpus, {"cat": ("noun.animal", "noun.person")})

    lexicon = load_wordnet(corpus, sha256=digest)

    assert lexicon.noun_file("cats") == "noun.animal"


def test_a_word_is_common_only_when_wordnet_stores_it_lower_case(tmp_path: Path) -> None:
    corpus = tmp_path / "wordnet.zip"
    digest = write_corpus(corpus, {"meadow": ("noun.location",), "Northvale": ("noun.location",)})

    lexicon = load_wordnet(corpus, sha256=digest)

    assert lexicon.is_common_word("Meadow")
    assert not lexicon.is_common_word("Northvale")


def test_a_missing_corpus_names_the_command_that_fetches_it(tmp_path: Path) -> None:
    with pytest.raises(WordNetUnavailable, match="models fetch"):
        load_wordnet(tmp_path / "wordnet.zip")


def test_a_corpus_that_is_not_the_pinned_one_is_refused(tmp_path: Path) -> None:
    corpus = tmp_path / "wordnet.zip"
    write_corpus(corpus, {"cat": ("noun.animal",)})

    with pytest.raises(WordNetUnavailable, match="not the pinned WordNet corpus"):
        load_wordnet(corpus)


_POSIX = pytest.mark.skipif(os.name != "posix", reason="file ownership is POSIX")


def _corpus_with_mode(tmp_path: Path, mode: int) -> tuple[Path, str]:
    corpus = tmp_path / "wordnet" / "wordnet.zip"
    digest = write_corpus(corpus, {"cat": ("noun.animal",)})
    corpus.chmod(mode)
    return corpus, digest


@_POSIX
def test_a_corpus_this_account_owns_is_read(tmp_path: Path) -> None:
    corpus, digest = _corpus_with_mode(tmp_path, 0o644)

    assert load_wordnet(corpus, sha256=digest).noun_file("cat") == "noun.animal"


@_POSIX
def test_a_corpus_group_writable_by_this_process_own_group_is_read(tmp_path: Path) -> None:
    # Kubernetes' fsGroup: the volume's files belong to the pod's group and carry its write bit,
    # and the app runs in that group. Nobody outside the pod can write them (#3031).
    corpus, digest = _corpus_with_mode(tmp_path, 0o664)
    assert corpus.stat().st_gid in {os.getegid(), *os.getgroups()}

    assert load_wordnet(corpus, sha256=digest).noun_file("cat") == "noun.animal"


@_POSIX
def test_a_corpus_group_writable_by_a_foreign_group_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    corpus, digest = _corpus_with_mode(tmp_path, 0o664)
    # WHY: a file in a group this account is not in needs root to make; the ids stand in.
    monkeypatch.setattr(os, "getegid", lambda: corpus.stat().st_gid + 1)
    monkeypatch.setattr(os, "getgroups", lambda: [corpus.stat().st_gid + 1])

    with pytest.raises(WordNetUnavailable, match="group-writable"):
        load_wordnet(corpus, sha256=digest)


@_POSIX
def test_a_world_writable_corpus_is_refused(tmp_path: Path) -> None:
    corpus, digest = _corpus_with_mode(tmp_path, 0o666)

    with pytest.raises(WordNetUnavailable, match="world-writable"):
        load_wordnet(corpus, sha256=digest)


@_POSIX
def test_a_corpus_another_account_owns_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    corpus, digest = _corpus_with_mode(tmp_path, 0o644)
    # WHY: a file another account owns needs root to make; this account's id stands in.
    monkeypatch.setattr(os, "geteuid", lambda: corpus.stat().st_uid + 1)

    with pytest.raises(WordNetUnavailable, match="owned by another account"):
        load_wordnet(corpus, sha256=digest)


def _people_words(tmp_path: Path) -> WordNetLexicon:
    corpus = tmp_path / "wordnet.zip"
    digest = write_corpus(
        corpus,
        {
            "person": ("noun.person",),
            "juvenile": (Sense("noun.person", kind_of="person.n.01"),),
            "child": (
                Sense("noun.person", kind_of="juvenile.n.01", also=("kid",)),
                Sense("noun.person", kind_of="person.n.01"),
            ),
            "baby": (Sense("noun.person", kind_of="child.n.02"),),
            "male_offspring": (Sense("noun.person", kind_of="child.n.02"),),
            "female_offspring": (Sense("noun.person", kind_of="child.n.02"),),
            "son": (Sense("noun.person", kind_of="male_offspring.n.01"),),
            "daughter": (Sense("noun.person", kind_of="female_offspring.n.01"),),
            "mother": (Sense("noun.person", kind_of="person.n.01"),),
            "friend": (Sense("noun.person", kind_of="person.n.01"),),
            "spouse": (Sense("noun.person", kind_of="person.n.01", also=("partner",)),),
            "wife": (Sense("noun.person", kind_of="spouse.n.01"),),
            "car": ("noun.artifact",),
            "time_period": ("noun.time",),
            "year": (Sense("noun.time", kind_of="time_period.n.01"),),
        },
        exceptions={"children": "child"},
    )
    return load_wordnet(corpus, sha256=digest)


def test_people_words_are_told_from_things_through_their_kinds(tmp_path: Path) -> None:
    lexicon = _people_words(tmp_path)

    assert lexicon.is_human("friends")
    assert not lexicon.is_human("cars")


def test_young_people_are_juveniles_or_offspring(tmp_path: Path) -> None:
    lexicon = _people_words(tmp_path)

    assert lexicon.is_young("children")
    assert lexicon.is_young("kids")
    assert lexicon.is_young("babies")
    assert not lexicon.is_young("friends")


def test_a_plural_is_told_by_its_noun_base(tmp_path: Path) -> None:
    lexicon = _people_words(tmp_path)

    assert lexicon.noun_base("children") == "child"
    assert lexicon.noun_base("car") == "car"
    assert lexicon.noun_base("xyzzy") is None


def test_a_time_period_is_one_of_wordnets_time_periods(tmp_path: Path) -> None:
    lexicon = _people_words(tmp_path)

    assert lexicon.is_time_period("years")
    assert not lexicon.is_time_period("cars")


def test_a_word_names_a_role_by_itself_or_through_its_kind(tmp_path: Path) -> None:
    lexicon = _people_words(tmp_path)

    assert lexicon.names_role("wife", "partner")
    assert lexicon.names_role("wife", "wife")
    assert not lexicon.names_role("friend", "partner")


def test_a_son_or_daughter_names_the_child_role_two_kinds_up(tmp_path: Path) -> None:
    # WordNet: son -> male_offspring -> child, so one level up never reaches "child".
    lexicon = _people_words(tmp_path)

    assert lexicon.names_role("son", "child")
    assert lexicon.names_role("daughter", "child")
    assert lexicon.names_role("son", "son")


@pytest.mark.parametrize(
    ("word", "role"),
    [
        ("son", "friend"),
        ("son", "partner"),
        ("son", "mother"),
        ("son", "daughter"),
        ("friend", "child"),
        ("friend", "son"),
        ("mother", "child"),
        ("wife", "child"),
    ],
)
def test_a_word_does_not_name_an_unrelated_role(tmp_path: Path, word: str, role: str) -> None:
    assert not _people_words(tmp_path).names_role(word, role)


def test_a_noun_gives_the_adjectives_wordnet_forms_from_it(lexicon: WordNetLexicon) -> None:
    """#2140: "snow" is "snowy" in a caption; a noun with no adjective gives none."""
    assert lexicon.derived_adjectives("snow") == {"snowy"}
    assert lexicon.derived_adjectives("snows") == {"snowy"}
    assert lexicon.derived_adjectives("cat") == frozenset()
