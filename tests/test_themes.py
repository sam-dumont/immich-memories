"""Themes: subjects a film's captions keep coming back to, and the pictures sure enough to show."""

from __future__ import annotations

import random
from dataclasses import replace
from datetime import datetime, timedelta

import numpy as np
import pytest

from immich_memories.analysis.structure.theme_words import subject_words
from immich_memories.analysis.structure.themes import Seen, ThemeSearch

_START = datetime(2030, 5, 1, 9)
OUTSIDE, INSIDE = {"location": "outdoor"}, {"location": "indoor"}


def find_themes(rows, prints=None):
    return ThemeSearch(rows).themes(prints or {})


def _outing(
    name: str,
    day: int,
    words: str,
    *,
    pictures: int = 4,
    shots: int = 0,
    facts: dict[str, str] | None = None,
) -> list[Seen]:
    """Pictures five minutes apart, the first of them in the film."""
    return [
        Seen(
            f"{name}-{day:02}-{n}",
            _START + timedelta(days=day, minutes=5 * n),
            frozenset(words.split()),
            OUTSIDE if facts is None else facts,
            shot=n < shots,
        )
        for n in range(pictures)
    ]


def _rest(days: int = 28) -> list[Seen]:
    """What else a month is made of: every day its own words."""
    return [
        row
        for day in range(days)
        for row in _outing("rest", day, f"alley{day} fence{day}", pictures=3, shots=1)
    ]


def _sea(**kept) -> list[Seen]:
    return [
        row
        for day in (3, 9, 15, 21)
        for row in _outing("sea", day, "wave sand pier", shots=1, **kept)
    ]


def _moved_to_noon(rows: list[Seen]) -> list[Seen]:
    return [replace(row, taken=row.taken + timedelta(hours=4)) for row in rows]


def test_what_several_days_say_together_is_a_theme():
    (theme,) = find_themes([*_rest(), *_moved_to_noon(_sea())])

    assert theme.shots[-1] == "sea-21-0"
    assert theme.extras
    assert all(key.startswith("sea") for key in (*theme.shots, *theme.extras))


def test_the_same_pictures_give_the_same_themes_in_any_order():
    rows = [*_rest(), *_moved_to_noon(_sea())]
    mixed = random.Random(4).sample(rows, len(rows))

    assert find_themes(mixed) == find_themes(rows)


@pytest.mark.parametrize("days", [(3,), (3, 4)])
def test_what_one_or_two_days_say_is_an_event_the_dates_tell(days):
    rows = [row for day in days for row in _outing("sea", day, "wave sand pier", pictures=9)]

    assert find_themes([*_rest(), *_moved_to_noon(rows)]) == ()


def test_a_film_of_one_day_has_its_moments_apart_by_the_hour():
    """Four times at the water in one long day are a subject of that day; one time is not."""

    def by_the_hour(*hours):
        return [
            replace(
                row,
                asset_id=f"{row.asset_id}@{hour}",
                taken=_START + timedelta(hours=hour, minutes=5 * n),
            )
            for hour in range(0, 15, 2)
            for n, row in enumerate(
                _outing("sea", 0, "wave sand pier", shots=1)
                if hour in hours
                else _outing("rest", 0, f"alley{hour} fence{hour}", pictures=3, shots=1)
            )
        ]

    assert len(find_themes(by_the_hour(2, 6, 10, 14))) == 1
    assert find_themes(by_the_hour(2)) == ()


def test_a_party_past_midnight_is_one_evening():
    party = [
        replace(row, taken=row.taken + timedelta(hours=13))
        for day in (3, 9)
        for row in _outing("sea", day, "wave sand pier", pictures=40, shots=1)
    ]

    assert len({row.taken.date() for row in party}) == 4
    assert find_themes([*_rest(), *party]) == ()


def test_words_alone_prove_little_indoors():
    """Every room has a table and a chair, so indoors a theme needs one activity too."""
    room = _moved_to_noon(_sea(facts=INSIDE))
    painting = _moved_to_noon(_sea(facts=INSIDE | {"activity": "painting"}))

    assert find_themes([*_rest(), *room]) == ()
    assert len(find_themes([*_rest(), *painting])) == 1


def test_a_period_without_captions_has_no_theme():
    silent = [replace(row, words=frozenset()) for row in [*_rest(), *_sea()]]

    assert find_themes(silent) == ()
    assert find_themes([]) == ()


def test_a_theme_ends_at_a_shot_of_the_film_that_can_move():
    rows = [replace(row, stays=row.shot) for row in _moved_to_noon(_sea())]

    assert find_themes([*_rest(), *rows]) == ()


def test_an_outing_the_film_shows_already_adds_one_more_picture_at_most():
    (theme,) = find_themes([*_rest(), *_moved_to_noon(_sea())])
    outings = [key.rpartition("-")[0] for key in (*theme.shots, *theme.extras)]

    assert max(map(outings.count, outings)) <= 2


def test_extras_look_different_from_each_other():
    """Three of four pictures of every outing look the same; the fourth is asked first."""
    rows = _moved_to_noon(_sea())
    prints = {row.asset_id: np.eye(8)[7 if row.asset_id[-1] == "3" else 0] for row in rows}
    (theme,) = find_themes([*_rest(), *rows], prints)

    assert theme.extras[0].endswith("-3")


def test_a_second_picture_of_an_outing_waits_for_the_other_outings():
    """Every picture looks like nothing else, but two of one outing are still one moment."""
    days = range(2, 28, 2)
    sea = [
        row for day in days for row in _outing("sea", day, "wave sand pier", shots=day == days[-1])
    ]
    # The first picture of each says the most.
    said = [row.words if row.asset_id[-1] == "0" else row.words - {"sand"} for row in sea]
    rows = [replace(row, words=words) for row, words in zip(_moved_to_noon(sea), said, strict=True)]
    prints = {row.asset_id: np.eye(60)[n] for n, row in enumerate(rows)}
    (theme,) = find_themes([*_rest(), *rows], prints)
    outings = [key.rpartition("-")[0] for key in (*theme.shots, *theme.extras)]

    assert len(theme.extras) == 12
    assert len(set(outings)) == len(outings)


def test_asked_again_it_answers_as_if_asked_for_the_first_time():
    """What is refused goes, what was looked at counts, and nothing older lingers."""
    rows = [*_rest(), *_moved_to_noon(_sea())]
    search = ThemeSearch(rows)
    (first,) = search.themes({})
    prints = {row.asset_id: np.eye(200)[n] for n, row in enumerate(rows)}
    refused = set(first.extras[:2])

    (again,) = search.themes(prints, refused)

    assert not refused & set(again.extras)
    assert (again,) == ThemeSearch(rows).themes(prints, refused)


def test_a_film_never_gets_one_subject_twice_under_two_names():
    """Some days have the sea by its waves and some by its boats, and a single one by both."""
    said = {2: "wave sand mast hull"}
    said |= dict.fromkeys((3, 4, 5), "wave sand") | dict.fromkeys((6, 7, 8), "mast hull")
    rows = [row for day, words in said.items() for row in _outing("sea", day, words, shots=1)]

    (_theme,) = find_themes([*_rest(), *_moved_to_noon(rows)])


def test_a_subject_is_what_ends_its_phrase():
    texts = ["a yellow bucket on a beach", "the yellow bucket by the beach"] * 4
    found = subject_words({str(n): [text] for n, text in enumerate(texts)})

    assert found["0"] == {"bucket", "beach"}


def test_people_and_what_they_wear_are_no_subject():
    text = "a young woman wearing a striped jacket is holding a kite"
    found = subject_words({str(n): [text] for n in range(8)})

    assert found["0"] == {"kite"}


def test_a_word_read_a_few_times_says_nothing_yet():
    assert subject_words({"a": ["a kite on a hill"]}) == {"a": frozenset()}


def test_a_label_the_caption_does_not_bear_out_brings_nothing_in():
    """A label is easily read wrong: a present unwrapped at noon was once "eating"."""
    eating = {"activity": "eating", "location": "outdoor"}
    rows = [replace(row, facts=eating) for row in _moved_to_noon(_sea())]
    wrong = {
        row.asset_id: replace(row, facts=eating, shot=False)
        for row in _moved_to_noon(_outing("gift", 12, "gift ribbon paper"))
    }
    (theme,) = find_themes([*_rest(), *rows, *wrong.values()])

    assert not wrong.keys() & {*theme.shots, *theme.extras}


def test_a_word_that_is_only_rare_says_nothing_for_a_subject():
    pond = replace(_moved_to_noon(_outing("pond", 12, "sand fish reed heron"))[0], shot=False)
    (theme,) = find_themes([*_rest(), *_moved_to_noon(_sea()), pond])

    assert pond.asset_id not in theme.extras
