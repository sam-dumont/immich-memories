"""The very energetic styles need a film that earns them: action for drum and bass and post-rock,
a crowd for funk. Post-rock under a nostalgic film is free. Library picks follow the same rule."""

from __future__ import annotations

import json
import random

import pytest

from immich_memories.audio.bundled_music import bundled_track_for_mood
from immich_memories.audio.film_mood import FilmFacts, style_gate_for
from immich_memories.audio.generators.ace_step_captions import (
    MOOD_STYLE_TESTS,
    build_ace_caption_structured,
    pick_style,
    styles_for_mood,
)
from immich_memories.audio.style_gate import StyleGate

ACTION = StyleGate(action=True)
PARTY = StyleGate(party=True)
NOTHING = StyleGate()


def _film(looks=None, music=0, crowded=0) -> FilmFacts:
    return FilmFacts(shots=20, with_music=music, crowded=crowded, liveliness=looks)


# A quiet month, a party, a ski day, and an energetic film low in both.
def test_a_quiet_month_earns_nothing_even_if_its_mood_were_energetic():
    assert style_gate_for(_film(0.1), "calm") == NOTHING
    assert style_gate_for(_film(0.1), "energetic") == NOTHING


def test_a_party_earns_funk_only():
    gate = style_gate_for(_film(0.5, crowded=9), "energetic")

    assert gate == StyleGate(action=False, party=True)


def test_music_in_the_shots_own_sound_also_makes_a_party():
    assert style_gate_for(_film(0.5, music=6), "energetic").party


def test_a_ski_day_earns_post_rock_and_drum_and_bass_only():
    gate = style_gate_for(_film(0.9), "energetic")

    assert gate == StyleGate(action=True, party=False)


def test_an_energetic_film_between_still_and_lively_without_company_earns_nothing():
    assert style_gate_for(_film(0.5, crowded=2, music=1), "energetic") == NOTHING


def test_a_crowd_that_only_stands_still_is_no_party():
    assert style_gate_for(_film(0.1, crowded=18), "energetic") == NOTHING


def test_a_film_nobody_could_read_earns_a_party_by_its_company_and_no_action():
    assert style_gate_for(_film(crowded=9), "energetic") == PARTY
    assert style_gate_for(_film(), "energetic") == NOTHING


def test_the_moods_of_the_energetic_folder_earn_the_same():
    assert style_gate_for(_film(0.9), "exciting") == ACTION


def test_a_lively_film_that_is_not_energetic_earns_nothing():
    assert style_gate_for(_film(1.0, crowded=15), "happy") == NOTHING


def test_a_film_with_no_shots_earns_nothing():
    assert style_gate_for(FilmFacts(), "energetic") == NOTHING


def test_the_gated_styles_leave_the_energetic_pool_until_earned():
    assert set(styles_for_mood("energetic", NOTHING)) == {"lofi"}
    assert set(styles_for_mood("energetic", ACTION)) == {"lofi", "postrock", "dnb"}
    assert set(styles_for_mood("energetic", PARTY)) == {"lofi", "funk"}
    assert "electronic" not in styles_for_mood("energetic", ACTION)


def test_funk_and_drum_and_bass_are_gated_in_every_row_and_post_rock_in_every_but_nostalgic():
    for mood in ("happy", "energetic", "calm", "nostalgic"):
        assert not NOTHING.allows("funk", mood) and not ACTION.allows("funk", mood)
        assert not NOTHING.allows("dnb", mood) and not PARTY.allows("dnb", mood)
    assert not NOTHING.allows("postrock", "energetic")
    assert NOTHING.allows("postrock", "nostalgic") and NOTHING.allows("piano", "energetic")


def test_post_rock_is_free_in_a_nostalgic_film_and_so_are_the_moods_that_borrow_its_row():
    for mood in ("nostalgic", "sad", "melancholic", "mysterious"):
        assert "postrock" in styles_for_mood(mood, NOTHING)


def test_no_mood_is_ever_left_without_a_style():
    for mood in MOOD_STYLE_TESTS:
        assert styles_for_mood(mood, NOTHING), mood


def test_a_gated_style_never_survives_a_readers_genre_yield_either():
    from immich_memories.audio.mood_analyzer import VideoMood

    detail = VideoMood(primary_mood="energetic", genre_suggestions=["funk", "drum and bass"])

    for seed in range(30):
        style = pick_style(
            "energetic", genres=detail.genre_suggestions, rng=random.Random(seed), gate=NOTHING
        )
        assert style == "lofi"
    assert pick_style("energetic", genres=["funk"], gate=PARTY) == "funk"


def test_a_refused_style_leaves_every_mood_and_the_reader_cannot_bring_it_back():
    from immich_memories.audio.mood_analyzer import VideoMood

    gate = StyleGate(refused=("Piano", "lofi", "polka"))
    detail = VideoMood("calm", genre_suggestions=["piano"], specific_style="slow polka band")

    for mood in MOOD_STYLE_TESTS:
        for seed in range(20):
            made = build_ace_caption_structured(
                mood, mood_detail=detail, rng=random.Random(seed), gate=gate
            )
            assert made.style_key not in ("piano", "lofi")
            assert "polka" not in made.caption


def test_refusing_every_style_says_which_setting_did_it():
    every = tuple(style for table in MOOD_STYLE_TESTS.values() for style in table)

    with pytest.raises(ValueError, match="refused_genres"):
        pick_style("calm", gate=StyleGate(refused=every))


def test_an_explicit_style_is_still_used_as_asked():
    assert pick_style("calm", style="dnb", gate=NOTHING) == "dnb"


def test_a_caption_for_a_film_that_earned_nothing_never_names_the_loud_styles():
    for seed in range(40):
        result = build_ace_caption_structured("energetic", rng=random.Random(seed), gate=NOTHING)
        assert result.style_key == "lofi"


# The library: music-v5 keeps the loud styles too (drum and bass, post-rock, funk); the gate decides when one plays.
def _library(tmp_path):
    for mood, names in {
        "energetic": ["calm_one.opus", "funk_one.opus", "dnb_one.opus", "rock_one.opus"],
        "nostalgic": ["rock_nostalgic.opus", "lofi_nostalgic.opus"],
    }.items():
        (tmp_path / mood).mkdir()
        for name in names:
            (tmp_path / mood / name).write_bytes(b"x")
    (tmp_path / "styles.json").write_text(
        json.dumps(
            {
                "energetic/funk_one.opus": "funk",
                "energetic/dnb_one.opus": "Drum and Bass",
                "energetic/rock_one.opus": "post-rock",
                "nostalgic/rock_nostalgic.opus": "post-rock",
            }
        )
    )
    return tmp_path


def _picks(library, mood, gate) -> set[str]:
    return {bundled_track_for_mood(mood, library=library, gate=gate).name for _ in range(80)}


@pytest.mark.parametrize(
    ("gate", "expected"),
    [
        (NOTHING, {"calm_one.opus"}),
        (ACTION, {"calm_one.opus", "dnb_one.opus", "rock_one.opus"}),
        (PARTY, {"calm_one.opus", "funk_one.opus"}),
    ],
)
def test_the_library_plays_a_tagged_track_only_for_the_film_that_earned_it(
    tmp_path, gate, expected
):
    assert _picks(_library(tmp_path), "energetic", gate) == expected


def test_a_nostalgic_film_can_play_a_post_rock_library_track(tmp_path):
    assert "rock_nostalgic.opus" in _picks(_library(tmp_path), "nostalgic", NOTHING)


def test_a_library_without_style_tags_is_unaffected(tmp_path):
    (tmp_path / "energetic").mkdir()
    (tmp_path / "energetic" / "a.opus").write_bytes(b"x")

    assert bundled_track_for_mood("energetic", library=tmp_path, gate=NOTHING).name == "a.opus"


def test_the_gate_travels_with_the_generation_request(tmp_path):
    from immich_memories.audio.generators.base import GenerationRequest
    from immich_memories.audio.generators.music_take import caption_for

    for seed in range(30):
        request = GenerationRequest(
            prompt="energetic", duration_seconds=30, output_dir=tmp_path, seed=seed
        )
        assert caption_for(request).style_key == "lofi"
    party = GenerationRequest(
        prompt="energetic", duration_seconds=30, output_dir=tmp_path, style_gate=PARTY
    )
    assert party.style_gate.party


def test_the_isolated_acestep_worker_gets_the_gate_back_whole_after_json(tmp_path):
    import dataclasses

    from immich_memories.audio.generators.ace_step_isolated import request_from_payload
    from immich_memories.audio.generators.base import GenerationRequest

    sent = dataclasses.asdict(
        GenerationRequest(
            prompt="energetic", duration_seconds=30, output_dir=tmp_path, style_gate=ACTION
        )
    )
    sent["output_dir"] = str(tmp_path)

    assert request_from_payload(json.loads(json.dumps(sent))).style_gate == ACTION


def test_a_refused_style_of_the_library_never_plays_and_another_mood_is_nearer_than_silence(
    tmp_path,
):
    library = _library(tmp_path)

    assert _picks(library, "nostalgic", StyleGate(refused=("post-rock",))) == {
        "lofi_nostalgic.opus"
    }
    (library / "nostalgic" / "lofi_nostalgic.opus").unlink()
    assert _picks(library, "nostalgic", StyleGate(refused=("post-rock",))) == {"calm_one.opus"}
