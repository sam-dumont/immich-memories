"""Flash plans its own tempo; a mood's band keeps it from writing 167 bpm for a calm piano."""

from __future__ import annotations

import pytest

from immich_memories.audio.generators.ace_step_captions import (
    MOOD_PROFILES,
    STYLE_PROFILES,
    compose_caption,
)
from immich_memories.audio.generators.flash_tempo import (
    MOOD_TEMPO_BANDS,
    STYLE_TEMPO_BANDS,
    tempo_band,
)
from immich_memories.audio.generators.flash_worker import clamp

_LATER_STYLES = set(STYLE_TEMPO_BANDS)


def test_the_167_bpm_serene_piano_is_held_to_the_calm_band():
    assert clamp(167, tempo_band("calm", "piano")) == 100


def test_a_tempo_inside_its_band_is_kept_as_flash_wrote_it():
    assert clamp(84, tempo_band("calm", "piano")) == 84


def test_too_slow_a_tempo_is_raised_to_the_bottom_of_the_band():
    assert clamp(40, tempo_band("energetic", "funk")) == 90


def test_every_mood_has_a_band():
    assert set(MOOD_TEMPO_BANDS) == set(MOOD_PROFILES)


@pytest.mark.parametrize("mood", sorted(MOOD_PROFILES))
@pytest.mark.parametrize("style", sorted(set(STYLE_PROFILES) - _LATER_STYLES))
def test_the_band_holds_every_tempo_the_app_gives_that_mood_today(mood, style):
    _, bpm, _ = compose_caption(mood, style)

    low, high = tempo_band(mood, style)

    assert low <= bpm <= high


def test_drum_and_bass_keeps_its_genre_tempo_whatever_the_mood():
    assert clamp(172, tempo_band("calm", "dnb")) == 172
    assert clamp(120, tempo_band("energetic", "dnb")) == 160


def test_a_free_form_style_uses_the_mood_band():
    assert tempo_band("happy", "") == MOOD_TEMPO_BANDS["happy"]
