"""Which faces a person's run through time shows."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any

import pytest

from immich_memories.analysis.structure.face_series import (
    MOST_FACES,
    FacePhoto,
    clear_faces,
    face_series,
)
from immich_memories.photos.face_eyes import SeenEyes

_SINCE = datetime(2024, 3, 1)
_UNTIL = datetime(2025, 3, 1)
_CLEAR = SeenEyes(
    left=(0.4, 0.4),
    right=(0.6, 0.4),
    settled=True,
    apart=80,
    dark=0.7,
    open=0.6,
    with_lights=(0.7, 0.6),
    turned=0.02,
    leans=1.0,
    light=0.55,
    burnt=0.0,
    tint=(8.0, 12.0),
)


def _face(
    day: float,
    name: str = "",
    starred: bool = False,
    apart: float = 200,
    bare: float = 0.0,
    **seen: Any,
):
    taken = _SINCE + timedelta(days=day, hours=12)
    seen = {"with_lights": (seen.get("dark", 0.7), seen.get("open", 0.6))} | seen
    return FacePhoto(
        name or f"day-{day:05.1f}", taken, starred, replace(_CLEAR, **seen), apart, bare
    )


# They look down at a cake.
_LAST = _face(364.2, "last", dark=0.3, open=0.1)


def test_a_year_of_photos_gives_one_face_every_six_days():
    found = face_series([_face(day / 2) for day in range(720)], _SINCE, _UNTIL, _LAST)
    assert len(found) >= MOST_FACES - 1 and found[-1] == _LAST
    apart = [(b.taken - a.taken).days for a, b in zip(found, found[1:], strict=False)]
    assert max(apart) <= 12
    assert found == sorted(found, key=lambda face: face.taken)


def test_a_whole_life_has_as_many_faces_further_apart():
    faces = [_face(day) for day in range(0, 5 * 365, 2)]
    found = face_series(faces, _SINCE, _SINCE + timedelta(days=5 * 365), _face(5 * 365 - 1, "last"))
    assert MOST_FACES - 2 <= len(found) <= MOST_FACES


@pytest.mark.parametrize(
    "unclear",
    [
        {"settled": False},
        {"turned": -0.4},
        {"leans": 28.0},
        {"light": 0.2},
        {"burnt": 0.1},
        {"dark": 0.4},
        {"open": 0.3},
        {"apart": 40},
        {"bare": 0.4},
    ],
)
def test_a_face_that_is_not_clear_is_left_out(unclear: dict[str, Any]):
    others = [_face(day) for day in range(5)]
    assert _face(6, "unclear", **unclear) not in clear_faces(
        [*others, _face(6, "unclear", **unclear)]
    )
    assert len(clear_faces([*others, _face(6, "unclear", **unclear)])) == 5


def test_eyes_that_are_never_very_dark_are_measured_on_the_same_person():
    faces = [_face(day, dark=0.35, open=0.3) for day in range(8)]
    glasses, closed = (
        _face(9, "glasses", dark=0.2, open=0.3),
        _face(9, "closed", dark=0.35, open=0.1),
    )
    assert clear_faces([*faces, glasses, closed]) == faces


@pytest.mark.parametrize("light", [0.12, 0.2, 0.35, 0.55, 0.75])
def test_a_face_is_in_the_dark_only_beside_the_persons_others(light: float):
    """Fair light on the darkest skin reads below a poorly lit pale face."""
    faces = [_face(day, light=light) for day in range(8)]
    in_the_dark = _face(9, "in the dark", light=light / 2)

    assert clear_faces([*faces, in_the_dark]) == faces
    assert face_series([_face(day, light=light) for day in range(0, 365, 6)], _SINCE, _UNTIL, _LAST)


def test_a_starred_photo_wins_over_one_that_is_as_clear():
    faces = [_face(day) for day in range(0, 365, 6)]
    starred = _face(120.4, "starred", starred=True)
    assert starred in face_series([*faces, starred], _SINCE, _UNTIL, _LAST)


def test_eyes_that_are_open_only_without_a_window_in_them_are_no_first_choice():
    faces = [_face(day) for day in range(0, 365, 6)]
    window = _face(120.4, "window", starred=True, with_lights=(0.4, 0.3))
    assert window in clear_faces([*faces, window])
    assert window not in face_series([*faces, window], _SINCE, _UNTIL, _LAST)
    without_the_others = [face for face in faces if abs((face.taken - window.taken).days) > 6]
    assert window in face_series([*without_the_others, window], _SINCE, _UNTIL, _LAST)


def test_lids_half_down_and_a_photo_that_ends_on_the_screen_count_against_a_star():
    faces = [_face(day) for day in range(0, 365, 6)]
    sleepy = _face(120.4, "sleepy", starred=True, dark=0.6, open=0.4)
    bare = _face(150.4, "bare", starred=True, bare=0.15)
    assert {sleepy, bare}.isdisjoint(face_series([*faces, sleepy, bare], _SINCE, _UNTIL, _LAST))


@pytest.mark.parametrize(
    ("empty", "every", "faces"),
    [
        ((0, 31), 5, True),
        ((150, 205), 5, True),
        ((150, 215), 5, False),
        ((0, 62), 5, False),
        # Too few are left to see time pass.
        ((0, 31), 13, False),
        # As few do when no month is missing.
        ((0, 0), 13, True),
    ],
)
def test_a_month_without_a_clear_face_is_skipped_when_enough_others_are_left(empty, every, faces):
    since, until = empty
    clear = [_face(day) for day in range(0, 364, every) if not since <= day < until]
    found = face_series(clear, _SINCE, _UNTIL, _LAST)
    assert bool(found) == faces
    assert not found or (found[-1] == _LAST and len(found) >= (30 if until else 24))


def test_two_months_without_a_clear_face_mean_no_run():
    faces = [_face(day) for day in range(365) if not 180 <= day < 245]
    assert face_series(faces, _SINCE, _UNTIL, _LAST) == []
    assert face_series([], _SINCE, _UNTIL, _LAST) == []
