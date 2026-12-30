"""Colour pictures of a stretch of a playback: the right moment, whatever the rate."""

from __future__ import annotations

import subprocess

import numpy as np
import pytest

from immich_memories.processing.playback_keyframes import PlaybackIndex
from tests.walking_figures import RATE, save_video

_BARS = 8


@pytest.fixture(scope="module")
def numbered(tmp_path_factory):
    """Every frame carries its own number, as black and white bars."""
    frames = np.zeros((180, 480, 270, 3), np.uint8)
    for number in range(len(frames)):
        for bar in range(_BARS):
            if number >> bar & 1:
                frames[number, bar * 60 : (bar + 1) * 60] = 255
    return save_video(tmp_path_factory.mktemp("numbered") / "n.mp4", frames).read_bytes()


def _numbers(pictures):
    rows = ((np.arange(_BARS) + 0.5) * pictures.shape[1] / _BARS).astype(int)
    bright = pictures[:, rows, pictures.shape[2] // 2, 0] > 128
    return (bright * 2 ** np.arange(_BARS)).sum(1)


@pytest.mark.parametrize("rate", [7.5, 15, 30])
@pytest.mark.parametrize("start", [0.0, 1.0, 1.62, 2.35])
def test_a_picture_is_the_one_on_screen_at_its_moment(numbered, tmp_path, rate, start):
    index = PlaybackIndex(lambda at, size: (numbered[at : at + size], len(numbered)))

    pictures = index.pictures(start, start + 2, rate=rate, width=270, workdir=tmp_path)

    asked = start + np.arange(len(pictures)) / rate
    late = _numbers(pictures) / RATE - asked
    # The first one may be the next frame: nothing before the start is decoded.
    assert np.all(late[1:] <= 0.002) and np.all(late[1:] > -1 / RATE - 0.002)
    assert abs(late[0]) <= 1 / RATE


def test_two_reads_from_different_seconds_agree_about_a_moment(numbered, tmp_path):
    """A read that starts at a third of a second shows the same picture there as any other."""
    index = PlaybackIndex(lambda at, size: (numbered[at : at + size], len(numbered)))
    first, moment = 1 + 11 / 15, 1 + 11 / 15 + 2 / 15

    [from_one] = _numbers(index.pictures(1, 3, rate=15, width=270, workdir=tmp_path))[[13]]
    [from_near] = _numbers(index.pictures(first, 3, rate=15, width=270, workdir=tmp_path))[[2]]

    assert from_one == from_near == round(moment * RATE)


def test_a_stretch_without_a_picture_says_so(numbered, tmp_path):
    index = PlaybackIndex(lambda at, size: (numbered[at : at + size], len(numbered)))

    with pytest.raises(ValueError, match="no pictures"):
        index.pictures(60, 62, rate=15, width=270, workdir=tmp_path)


def test_pictures_with_sound_between_them_take_a_few_requests(tmp_path):
    """A phone writes a little sound after every few pictures; each seek costs a NAS its time."""
    film = tmp_path / "phone.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x240:r=30:d=6"]
        + ["-f", "lavfi", "-i", "sine=440:d=6", "-c:v", "libx264", "-c:a", "aac"]
        + ["-max_interleave_delta", "1", "-movflags", "+faststart", str(film)],
        check=True,
    )
    data, asked = film.read_bytes(), []

    def read(at: int, size: int) -> tuple[bytes, int]:
        asked.append(size)
        return data[at : at + size], len(data)

    index = PlaybackIndex(read)
    asked.clear()

    assert len(index.pictures(1.0, 5.0, rate=10, width=320, workdir=tmp_path)) == 40
    assert len(asked) <= 2
