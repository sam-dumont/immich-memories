"""Heads followed against the background: a real face from the public library, moved by hand."""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np
import pytest

from immich_memories.analysis.clips.head_moves import RATE, head_moves
from immich_memories.photos.face_detector import FaceDetector

_PEOPLE = Path(__file__).parent / "e2e/fixtures/library/cast-0708-alex-and-mo-pulling-faces.jpg"
_HIGH = 96


@pytest.fixture(scope="module")
def detector() -> FaceDetector:
    return FaceDetector(sure=0.6)


@pytest.fixture(scope="module")
def head(detector) -> np.ndarray:
    """One head with some of what is around it, its face `_HIGH` pixels high."""
    picture = cv2.imread(str(_PEOPLE))
    face = detector.faces(picture)[0]
    high = face.bottom - face.top
    top, left = max(0, int(face.top - high * 0.4)), max(0, int(face.left - high * 0.3))
    cut = picture[top : int(face.bottom + high * 0.3), left : int(face.right + high * 0.3)]
    return cv2.resize(cut, None, fx=_HIGH / high, fy=_HIGH / high, interpolation=cv2.INTER_AREA)


def _video(head, across, camera=lambda _: 0.0, larger=lambda _: 1.0, seconds=2.0):
    """The head `across(t)` heights into a view the camera turns `camera(t)` heights over."""
    noise = np.random.default_rng(3).integers(60, 200, (24, 120, 3), np.uint8)
    view = cv2.resize(noise, (2400, 480), interpolation=cv2.INTER_CUBIC)
    pictures = []
    for number in range(int(seconds * RATE)):
        at = number / RATE
        shift = int(200 + camera(at) * _HIGH)
        picture = view[:, shift : shift + 852].copy()
        this = cv2.resize(head, None, fx=larger(at), fy=larger(at))
        x = int(100 + (across(at) - camera(at)) * _HIGH)
        picture[150 : 150 + this.shape[0], x : x + this.shape[1]] = this
        pictures.append(picture)
    return np.array(pictures)


def _speed(pictures, detector) -> float:
    moves = head_moves(pictures, lambda one: detector.faces(one, longest=852))
    assert len(moves) >= len(pictures) * 0.7
    return float(np.median([move.speed for move in moves]))


def test_somebody_who_runs_past_has_the_speed_they_run_at(head, detector):
    assert _speed(_video(head, lambda t: 2.5 * t), detector) == pytest.approx(2.5, abs=0.35)


def test_somebody_who_stands_still_does_not_move(head, detector):
    assert _speed(_video(head, lambda _: 1.0), detector) < 0.25


def test_a_turning_camera_is_nobodys_action(head, detector):
    pictures = _video(head, lambda _: 5.0, camera=lambda t: 2.0 * t)

    assert _speed(pictures, detector) < 0.4


def test_a_camera_that_follows_a_runner_hides_nothing(head, detector):
    """They stay in the middle of the picture while the background flies by."""
    pictures = _video(head, lambda t: 3 + 2.5 * t, camera=lambda t: 2.5 * t)

    assert _speed(pictures, detector) == pytest.approx(2.5, abs=0.35)


def test_somebody_who_comes_nearer_is_seen_growing(head, detector):
    pictures = _video(head, lambda _: 1.0, larger=lambda t: 0.6 + 0.5 * t)
    moves = head_moves(pictures, lambda one: detector.faces(one, longest=852))

    assert moves[-1].height > 1.6 * moves[0].height


def test_two_people_keep_their_own_numbers_as_they_pass_each_other(head, detector):
    first = _video(head, lambda t: 2.0 * t)
    second = _video(head, lambda t: 6.0 - 1.0 * t)
    rows = slice(150, 150 + head.shape[0])
    pictures = np.concatenate([first, second[:, rows]], axis=1)

    moves = head_moves(pictures, lambda one: detector.faces(one, longest=852))
    low = {move.who for move in moves if move.y > 0.8}
    high = {move.who for move in moves if move.y < 0.6}

    assert len(low) == len(high) == 1
    assert low != high


def test_without_a_face_there_is_nothing_to_follow(detector):
    grey = np.full((6, 240, 426, 3), 120, np.uint8)

    assert head_moves(grey, lambda one: detector.faces(one)) == []
