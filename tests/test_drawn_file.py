"""A drawn file is played through before a film counts on it."""

from __future__ import annotations

import shutil
import subprocess

import pytest

from immich_memories.processing.drawn_file import check_plays

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")


@pytest.fixture
def two_seconds(tmp_path):
    path = tmp_path / "drawn.mp4"
    source = "testsrc=size=64x36:rate=10:duration=2"
    command = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", source, "-g", "5", str(path)]
    subprocess.run(command, check=True, timeout=60)  # noqa: S603
    return path


def test_a_file_that_plays_for_as_long_as_it_says_is_fine(two_seconds):
    check_plays(two_seconds, 2.0)


def test_a_file_shorter_than_its_unit_is_refused(two_seconds):
    with pytest.raises(ValueError, match="20 pictures"):
        check_plays(two_seconds, 2.5)


def test_a_file_cut_off_in_the_middle_is_refused(tmp_path, two_seconds):
    # The container still names two seconds; half its pictures are gone.
    whole = two_seconds.read_bytes()
    start = whole.index(b"mdat") + 4
    two_seconds.write_bytes(whole[: start + 200] + bytes(len(whole[start + 200 :])))

    with pytest.raises(ValueError, match="drawn file"):
        check_plays(two_seconds, 2.0)


def test_a_file_that_is_not_there_is_refused(tmp_path):
    with pytest.raises(ValueError, match="decoded"):
        check_plays(tmp_path / "gone.mp4", 1.0)
