"""How the film tests read a film: decoded once, again when it is made anew, and searched whole."""

from __future__ import annotations

import os
from pathlib import Path
from subprocess import CompletedProcess

import numpy as np
import pytest

from tests.integration.features import film_slice


@pytest.fixture
def decoded(monkeypatch) -> list[str]:
    """The films decoded so far. A "film" here is its own frames, so none has to be encoded."""
    films: list[str] = []

    def decode(command, **_options):
        path = command[command.index("-i") + 1]
        films.append(path)
        return CompletedProcess(command, 0, stdout=Path(path).read_bytes())

    # WHY: ffmpeg is the one thing outside. What is tested is when it is asked.
    monkeypatch.setattr(film_slice.subprocess, "run", decode)
    return films


def _film(path, level: int, *, written: int) -> None:
    width, height = film_slice._SIZE
    path.write_bytes(np.full((2, height, width, 3), level, np.uint8).tobytes())
    os.utime(path, (written, written))


def test_a_film_is_decoded_once_for_all_that_is_asked_of_it(tmp_path, decoded):
    film = tmp_path / "film.mp4"
    _film(film, 10, written=1000)

    assert film_slice._frames(film).max() == film_slice._frames(film).max() == 10
    assert len(decoded) == 1


def test_a_portrait_clip_and_the_whole_film_need_separate_frames(tmp_path, decoded):
    film = tmp_path / "film.mp4"
    _film(film, 10, written=1000)

    whole = film_slice._frames(film)
    portrait = film_slice._frames(film, aspect=(720, 1280))

    assert portrait is not whole
    assert film_slice._frames(film, aspect=(720, 1280)) is portrait
    assert len(decoded) == 2


def test_a_new_film_at_the_same_path_is_decoded_again(tmp_path, decoded):
    film = tmp_path / "film.mp4"
    _film(film, 10, written=1000)
    film_slice._frames(film)

    _film(film, 20, written=1001)

    assert film_slice._frames(film).max() == 20
    assert len(decoded) == 2


def _noise(frames: int, seed: int) -> np.ndarray:
    width, height = film_slice._SIZE
    levels = np.random.default_rng(seed).integers(0, 256, (frames, height, width, 3))
    return levels.astype(np.float32)


@pytest.mark.parametrize("starts", [0, 17, 50])
def test_a_drawing_is_found_at_the_frame_it_starts_on(starts):
    film, drawing = _noise(60, 1), _noise(10, 2)
    film[starts : starts + 10] = drawing

    assert film_slice._place_of(drawing, film) == starts


def test_a_thin_line_distinguishes_two_drawings_on_the_same_ground():
    film = np.zeros_like(_noise(30, 1))
    film[:10, 5, :8] = 180
    film[15:25, 5, :16] = 180

    assert film_slice._place_of(film[15:25], film) == 15


def test_a_film_that_misses_the_end_of_a_drawing_does_not_play_it():
    film, drawing = _noise(60, 1), _noise(10, 2)
    film[17:25] = drawing[:8]

    assert film_slice._place_of(drawing, film) is None


def test_a_drawing_longer_than_the_film_is_not_in_it():
    assert film_slice._place_of(_noise(10, 2), _noise(5, 1)) is None


def test_a_mirrored_fit_cannot_hide_a_colour_change_beside_a_map(monkeypatch):
    import cv2

    from tests.integration.features.route_maps_in_hdr import _colour_difference

    fit = cv2.findTransformECC

    def mirrored(here, alone, start, motion, *args):
        if motion == cv2.MOTION_AFFINE:
            start[1, 1] = -1
            return 0.05, start
        return fit(here, alone, start, motion, *args)

    # WHY: OpenCV can flip a sparsely textured photo on one platform and align it on another.
    monkeypatch.setattr(cv2, "findTransformECC", mirrored)
    photo = _noise(1, 1)[0]
    change = np.array([0, 20, -10], dtype=np.float32)

    np.testing.assert_allclose(_colour_difference(photo + change, photo), change, atol=0.1)
