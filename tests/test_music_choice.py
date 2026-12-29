"""What ``--music`` can say besides naming a file."""

from __future__ import annotations

from pathlib import Path

import pytest

from immich_memories.music_choice import is_file, music_file, plays_recordings


@pytest.mark.parametrize(
    ("said", "recordings"), [(None, None), ("auto", None), ("recordings", True), ("song", False)]
)
def test_a_word_says_what_plays_and_names_no_file(said, recordings):
    assert plays_recordings(said) is recordings
    assert music_file(said) is None


@pytest.mark.parametrize(
    ("said", "configured", "recordings"),
    [
        (None, "recordings", True),
        ("auto", "song", False),
        ("song", "recordings", False),
        ("recordings", "song", True),
        ("song.mp3", "recordings", None),
    ],
)
def test_the_setting_decides_where_the_run_does_not(said, configured, recordings):
    assert plays_recordings(said, configured) is recordings


def test_anything_else_is_a_track():
    assert is_file("song.mp3")
    assert music_file("./song") == Path("song")
    assert plays_recordings("song.mp3") is None
