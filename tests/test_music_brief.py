"""Flash's genre is drawn from a large roster that fits the film (#3133)."""

from __future__ import annotations

import json
import re
from collections import Counter

import pytest

from immich_memories.audio.film_mood import FilmFacts, rules_mood
from immich_memories.audio.genre_roster import FAMILIES, GENRES
from immich_memories.audio.mood_analyzer import VideoMood
from immich_memories.audio.music_brief import brief_for

_TRIP = FilmFacts("trip", ("trip",), shots=20, moving=8, with_music=2, month=7)
_BIRTHDAY = FilmFacts("special_day", ("birthday",), shots=20, moving=9, month=3)
_QUIET = FilmFacts("monthly_highlights", (), shots=12, moving=0, month=2)
_CONCERT = FilmFacts("special_day", ("event",), shots=40, moving=30, with_music=32, month=9)
# A concert day shot mostly as photos: it reads as a celebration, not as a live film.
_PHOTO_CONCERT = FilmFacts("special_day", ("event",), shots=30, moving=7, with_music=7, month=6)

_REFUSED = re.compile(r"metal|goa|trance|psytrance|hardstyle|gabber|smooth jazz")
_EVERY_FAMILY = list(FAMILIES)


def _choices(facts: FilmFacts, detail: VideoMood | None = None, **kwargs):
    mood = (detail or rules_mood(facts).mood).primary_mood
    return brief_for(facts, mood, detail=detail, **kwargs)


def _draws(choices, seeds: int = 200):
    return [choices.draw(seed) for seed in range(seeds)]


def _loud(key: str) -> bool:
    return bool(GENRES[key].gate) or GENRES[key].energy == ("high",)


def test_the_roster_is_large_and_holds_nothing_refused():
    assert 60 <= len(GENRES) <= 100
    assert 12 <= len(FAMILIES) <= 15
    assert {row.family for row in GENRES.values()} == set(FAMILIES)
    for key, row in GENRES.items():
        assert not _REFUSED.search(f"{key} {row.label} {row.instruments}".lower()), key


@pytest.mark.parametrize("facts", [_TRIP, _BIRTHDAY, _CONCERT])
def test_the_same_film_gets_many_genres_over_its_seeds(facts):
    assert len({brief.genre for brief in _draws(_choices(facts))}) >= 10


def test_the_same_seed_gives_the_same_song():
    assert _choices(_TRIP).draw(41) == _choices(_TRIP).draw(41)


@pytest.mark.parametrize(
    "phrase",
    ["black metal with tremolo guitars", "goa trance", "smooth jazz saxophone", "nu-metal"],
)
def test_a_refused_style_never_comes_out(phrase):
    detail = VideoMood("energetic", "high", specific_style=phrase, genre_families=_EVERY_FAMILY)

    for brief in _draws(_choices(_CONCERT, detail), 100):
        assert not _REFUSED.search(brief.style.lower()), brief.style


@pytest.mark.parametrize("month", range(1, 13))
@pytest.mark.parametrize("memory_type", ["monthly_highlights", "trip", "on_this_day", "season"])
def test_a_quiet_film_never_gets_a_loud_genre(memory_type, month):
    facts = FilmFacts(memory_type, (), shots=12, moving=0, month=month)

    assert not [key for key in _choices(facts).shortlist if _loud(key)]


def test_an_excited_model_cannot_make_a_still_film_loud():
    detail = VideoMood(
        "energetic", "high", specific_style="drum and bass", genre_families=_EVERY_FAMILY
    )

    choices = _choices(_QUIET, detail)

    assert not [key for key in choices.shortlist if _loud(key)]
    assert choices.draw(1).style != "drum and bass"


def test_a_film_full_of_live_sound_is_offered_rock_without_a_model():
    choices = _choices(_CONCERT)

    families = {GENRES[key].family for key in choices.shortlist}
    assert "rock" in families
    assert not {"piano", "ambient"} & families
    assert "bossanova" not in choices.shortlist
    assert any(GENRES[b.genre].family == "rock" for b in _draws(choices))


def _families(choices, seeds: int = 1000) -> Counter:
    return Counter(GENRES[brief.genre].family for brief in _draws(choices, seeds))


def test_the_models_families_are_not_cut_down_by_the_kind_of_film():
    detail = VideoMood("energetic", "high", genre_families=["rock", "funk_disco", "film_score"])

    choices = _choices(_PHOTO_CONCERT, detail)

    rock = [key for key in choices.shortlist if GENRES[key].family == "rock"]
    assert {"garagerock", "punkrock", "hardrock", "classicrock"} <= set(rock)
    drawn = _families(choices)
    assert drawn["rock"] > 600
    assert drawn["rock"] > drawn["funk_disco"] > drawn["film_score"] > 0


def test_the_order_of_the_models_families_counts():
    first = _families(_choices(_TRIP, VideoMood("happy", genre_families=["latin", "rock"])))
    swapped = _families(_choices(_TRIP, VideoMood("happy", genre_families=["rock", "latin"])))

    assert first["latin"] > 2 * first["rock"]
    assert swapped["rock"] > 2 * swapped["latin"]


def test_without_a_model_each_family_is_as_likely_as_the_next():
    drawn = _families(_choices(_BIRTHDAY), 3000)
    # Reggae has only ska here, which is used sparingly.
    assert drawn.pop("reggae") < min(drawn.values()) / 2

    expected = 3000 / len(drawn)
    assert all(0.7 * expected < count < 1.3 * expected for count in drawn.values()), drawn


def test_a_quiet_film_whose_model_names_rock_still_gets_nothing_loud():
    detail = VideoMood("energetic", "high", genre_families=["rock"])

    choices = _choices(_QUIET, detail)

    assert choices.shortlist
    assert not [key for key in choices.shortlist if _loud(key)]


def test_the_model_chooses_the_families_and_code_draws_the_genre():
    detail = VideoMood("energetic", "high", genre_families=["rock"])

    briefs = _draws(_choices(_CONCERT, detail))

    assert {GENRES[brief.genre].family for brief in briefs} == {"rock"}
    assert len({brief.genre for brief in briefs}) >= 5
    assert briefs[0].chosen_by == "model"


def test_families_that_fit_nothing_leave_the_rules_shortlist():
    detail = VideoMood("energetic", "high", genre_families=["piano"])

    choices = _choices(_CONCERT, detail)

    assert choices.shortlist == _choices(_CONCERT, VideoMood("energetic", "high")).shortlist
    assert choices.draw(1).chosen_by == "facts"


def test_a_style_the_model_describes_wins_and_is_not_kept_in_the_evidence():
    detail = VideoMood("happy", specific_style="mariachi from Placeville with trumpets")

    brief = _choices(_TRIP, detail).draw(3)

    assert brief.style == "mariachi from Placeville with trumpets"
    assert "Placeville" not in json.dumps(brief.evidence())


def test_a_genre_used_lately_comes_back_less_often():
    detail = VideoMood("happy", genre_families=["latin"])
    plain = Counter(brief.genre for brief in _draws(_choices(_TRIP, detail), 600))
    favourite = plain.most_common(1)[0][0]

    after = _choices(_TRIP, detail, recent=(favourite,))

    assert Counter(b.genre for b in _draws(after, 600))[favourite] < plain[favourite] / 2


def test_the_evidence_says_what_was_offered_allowed_and_drawn():
    detail = VideoMood("happy", genre_families=["latin", "pop"])

    record = _choices(_TRIP, detail).draw(5).evidence()

    assert record["genre"] in record["shortlist"]
    assert record["model_families"] == ["latin", "pop"]
    assert record["seed"] == 5
    assert record["theme"] == "a summer trip"


# A film mostly in motion, with its own sound: what an epic genre has to see.
_ACTION = FilmFacts("trip", ("trip",), shots=20, moving=18, with_music=5, month=7)


def _share(choices, picked, seeds: int = 2000) -> float:
    return sum(picked(brief) for brief in _draws(choices, seeds)) / seeds


def test_a_genre_that_was_kept_weighs_a_little_more_than_an_unheard_one():
    weights = dict(_choices(_PHOTO_CONCERT).weights)
    heard = {key for key, row in GENRES.items() if row.heard[1]}

    assert len(heard) == 14 and "bluegrass" not in GENRES
    kept, unheard = weights["afrobeat"], weights["highlife"]
    assert unheard < kept <= 1.5 * unheard


def test_a_genre_to_use_sparingly_comes_up_rarely_even_alone_in_its_family():
    choices = _choices(_BIRTHDAY)
    families = {GENRES[key].family for key in choices.shortlist}
    assert [k for k in choices.shortlist if GENRES[k].family == "reggae"] == ["ska"]

    assert 0 < _share(choices, lambda b: b.genre == "ska") < 0.5 / len(families)


def test_an_epic_score_is_earned_by_motion_not_named_into_a_film():
    detail = VideoMood("energetic", "high", genre_families=["film_score"])

    assert "adventurescore" not in _choices(_PHOTO_CONCERT, detail).shortlist
    assert "adventurescore" in _choices(_ACTION, detail).shortlist


@pytest.mark.parametrize("mood", ["exciting", "dramatic"])
def test_the_moods_of_the_energetic_folder_earn_the_same_genres(mood):
    energetic = _choices(_PHOTO_CONCERT, VideoMood("energetic", "high"))

    assert _choices(_PHOTO_CONCERT, VideoMood(mood, "high")).shortlist == energetic.shortlist
    assert "poppunk" in energetic.shortlist


def test_a_quiet_film_in_an_energetic_mood_gets_nothing_loud():
    choices = _choices(_QUIET, VideoMood("exciting", "high"))

    assert not [key for key in choices.shortlist if _loud(key)]


def test_a_live_film_without_a_model_is_most_likely_rock():
    drawn = _families(_choices(_CONCERT), 2000)

    rock = drawn.pop("rock")
    assert rock > 600
    assert rock > 3 * max(drawn.values())
    assert len(drawn) >= 6


def test_a_family_with_one_fitting_genre_comes_back_less_after_playing():
    def pop(brief):
        return brief.genre == "citypop"

    before = _choices(_TRIP)
    assert [k for k in before.shortlist if GENRES[k].family == "pop"] == ["citypop"]

    after = _choices(_TRIP, recent=("citypop",))

    assert _share(after, pop) < _share(before, pop) / 2


def test_no_label_says_instrumental_since_the_description_adds_it():
    assert not [row.label for row in GENRES.values() if "instrumental" in row.label]


def test_the_two_reworded_genres_ask_for_what_was_wanted():
    assert GENRES["hardrock"].instruments.startswith("dry crunchy guitar riffs")
    assert GENRES["stompfolk"].instruments.startswith("foot stomps, handclaps")
    assert "banjo" not in GENRES["stompfolk"].instruments


@pytest.mark.parametrize("phrase", ["driving hard rock", "epic orchestral swell"])
def test_a_reader_phrase_for_a_loud_genre_still_has_to_be_earned(phrase):
    detail = VideoMood("energetic", "high", specific_style=phrase)

    assert _choices(_QUIET, detail).draw(1).chosen_by != "reader"
    assert _choices(_ACTION, detail).draw(1).chosen_by == "reader"
