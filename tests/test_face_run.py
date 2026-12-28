"""One face after the other, the eyes always on the same two points of the screen."""

from __future__ import annotations

import cv2
import numpy as np
import pytest

from immich_memories.processing import face_run
from immich_memories.processing.face_run import OPENS, Eyes, Face, FaceRun, bare_share, run_of
from tests.approved_evening import approved, in_the_film

_CANVAS = (270, 480)
_THEIR_PLACES = np.array([[90, 200], [180, 200]])


def _photo(eyes: Eyes, light: int = 120) -> np.ndarray:
    """A grey photo with a white dot for each eye."""
    photo = np.full((800, 600, 3), light, np.uint8)
    for x, y in eyes:
        cv2.circle(photo, (round(x * 600), round(y * 800)), 7, (255, 255, 255), -1)
    return photo


def _dots(frame: np.ndarray) -> np.ndarray:
    """The middles of the two light dots, the left one first."""
    light = (frame.max(axis=2) > 215).astype(np.uint8)
    count, _, _, middles = cv2.connectedComponentsWithStats(light)
    assert count == 3
    return middles[1:][np.argsort(middles[1:, 0])]


def _face(left: tuple[float, float], right: tuple[float, float], light: float = 0.5) -> Face:
    return Face((left, right), light, (0.0, 0.0))


_FACES = (
    _face((0.3, 0.4), (0.5, 0.4)),
    _face((0.45, 0.5), (0.6, 0.44)),
    _face((0.4, 0.3), (0.52, 0.33)),
)


def test_each_face_has_a_tenth_of_a_second_and_the_last_ones_more():
    found = run_of(53, 229)
    assert [face for face, _ in found] == list(range(53))
    assert [frames for _, frames in found] == [3] * 36 + [4] * 13 + [9, 12, 18, 30]


@pytest.mark.parametrize("frames", [90, 110, 150, 175, 229, 300])
def test_a_run_without_time_for_all_shows_fewer_from_all_along(frames: int):
    found = run_of(53, frames)
    faces, stays = zip(*found, strict=True)
    assert sum(stays) == frames
    assert min(stays) == 3
    assert (faces[0], faces[-1]) == (0, 52)
    apart = np.diff(faces)
    assert apart.min() >= 1 and np.ptp(apart) <= 1


def test_the_eyes_are_on_the_same_two_points_of_every_face():
    run = FaceRun(_FACES, _CANVAS)
    for n, face in enumerate(_FACES):
        found = _dots(run.face(n, _photo(face.eyes)))
        assert found == pytest.approx(_THEIR_PLACES, abs=1.0)


def test_a_photo_that_ends_inside_the_screen_goes_on_and_is_never_black():
    face = _face((0.05, 0.08), (0.45, 0.08))
    frame = FaceRun((face,), _CANVAS).face(0, _photo(face.eyes))
    assert frame.min() > 60


def test_what_a_photo_leaves_empty_is_known_before_it_is_drawn():
    covers, ends = ((0.45, 0.45), (0.55, 0.45)), ((0.05, 0.08), (0.45, 0.08))
    assert bare_share(covers, (600, 800), _CANVAS) == 0
    # At 0.375 of its size it reaches from 79 px to the right edge, and is 300 px high.
    shown = (270 - 79) * 300 / (270 * 480)
    assert bare_share(ends, (600, 800), _CANVAS) == pytest.approx(1 - shown, abs=0.03)


def test_a_dark_face_comes_part_of_the_way_to_the_light_of_the_others():
    dark = _face((0.3, 0.4), (0.5, 0.4), 80 / 255)
    frame = FaceRun((dark,), _CANVAS).face(0, _photo(dark.eyes, 80))
    assert 90 < np.median(frame) < 125


def test_the_last_face_opens_onto_its_whole_photo_which_then_stands():
    photo = _photo(_FACES[2].eyes)
    # The left three quarters of a photo of 3 to 4 on a screen of 9 to 16.
    opens = FaceRun(_FACES, _CANVAS).opening(photo, (0.0, 0.0, 0.75, 1.0))
    first, half, last, next_one = (opens(t) for t in (0.0, 0.9, OPENS, OPENS + 1 / 30))
    assert _dots(first) == pytest.approx(_THEIR_PLACES, abs=1.0)
    apart = [np.linalg.norm(np.diff(_dots(frame), axis=0)) for frame in (first, half, last)]
    assert apart[0] > apart[1] > apart[2]
    left, right = _FACES[2].eyes
    lands = [[x * 600 * 0.6, y * 800 * 0.6] for x, y in (left, right)]
    assert _dots(last) == pytest.approx(np.array(lands), abs=1.0)
    # Nothing jumps when the move ends.
    assert np.abs(last.astype(int) - next_one).mean() < 0.5


@pytest.mark.parametrize("size", [(3000, 4000), (700, 2600)], ids=["large", "narrow"])
def test_a_face_drawn_from_its_part_of_a_photo_is_the_same_as_from_all_of_it(size):
    rng = np.random.default_rng(3)
    small = rng.integers(0, 255, (size[1] // 20, size[0] // 20, 3), np.uint8)
    photo = cv2.resize(small, size, interpolation=cv2.INTER_CUBIC)
    face = Face(((0.55, 0.61), (0.72, 0.6)), 0.4, (4.0, 9.0))
    run = FaceRun([face, _FACES[0]], _CANVAS)
    scale, shift = face_run._on_the_eyes(face.eyes, size, _CANVAS)
    whole = face_run._laid(run._evened(photo, face), scale, shift, _CANVAS)
    assert np.abs(run.face(0, photo).astype(int) - whole).max() <= 1
    part, _ = face_run._on_the_screen(photo, scale, shift, _CANVAS)
    assert part.size < 0.7 * photo.size


# How far up the scale of an HDR film white is.
_WHITE = {"pq": 0.581, "hlg": 0.75}


@pytest.mark.parametrize("transfer", ["pq", "hlg"])
@pytest.mark.parametrize("light", [0.3, 0.8])
def test_skin_lighter_than_white_keeps_its_light_and_shows_no_edge(light: float, transfer: str):
    """HDR goes far above white. Cut off there, a face in the sun has flat patches."""
    white = _WHITE[transfer]
    skin = np.linspace(0.05, white / 0.75, 1200)[None, :, None] * np.array([1.0, 0.82, 0.7])
    photo = np.repeat(np.rint(skin * 65535), 4, axis=0).astype(np.uint16)
    others, own = _face((0.3, 0.4), (0.5, 0.4)), _face((0.3, 0.4), (0.5, 0.4), light)

    evened = FaceRun([others, own], _CANVAS, transfer)._evened(photo, own)

    before, after = (rows[0].max(axis=1) / 65535 for rows in (photo, evened))
    assert (np.diff(after[before > white + 0.01]) > 0).mean() > 0.95
    assert after[-1] > white * 1.2
    around_white = abs(before - white) < 0.05
    assert abs(np.diff(after[around_white])).max() < 0.004


@pytest.mark.parametrize("light", [0.3, 0.5, 0.8])
def test_ordinary_video_is_evened_exactly_as_approved(light: float):
    """The sum as it was when the look was approved, written out: not one value may differ."""
    photo = np.random.default_rng(5).integers(0, 256, (96, 96, 3), np.uint8)
    photo[:8], photo[8:16], photo[16:24] = 255, 0, (255, 0, 0)
    face = Face(((0.3, 0.4), (0.5, 0.4)), light, (10.0, 14.0))
    run = FaceRun([face, Face(face.eyes, 0.5, (2.0, 6.0))], _CANVAS)

    wanted = np.clip(
        np.rint(approved(photo.astype(np.float32) / 255.0, face, run._tint) * 255), 0, 255
    )

    np.testing.assert_array_equal(run._evened(photo, face), wanted.astype(np.uint8))


_SKIN = [(110, 70, 55), (190, 140, 115), (230, 190, 170), (60, 60, 60), (30, 50, 120)]
# What those became in a standard film on the day its look was approved, by the light of the face.
_APPROVED = {
    0.3: [(126, 88, 75), (212, 165, 142), (247, 211, 194), (70, 74, 76), (40, 63, 136)],
    0.62: [(107, 71, 59), (187, 141, 119), (226, 191, 174), (57, 60, 62), (19, 51, 122)],
    0.9: [(89, 54, 43), (170, 125, 103), (215, 180, 164), (43, 46, 48), (0, 37, 106)],
}


@pytest.mark.parametrize("light", _APPROVED)
def test_a_photo_is_evened_in_an_hdr_film_as_in_an_ordinary_one(light: float):
    """Evened by the film's own values a dark face got too light, and a warm one too pale."""
    face = Face(((0.3, 0.4), (0.5, 0.4)), light, (14.0, 26.0))
    faces = [face, Face(face.eyes, 0.5, (8.0, 14.0))]
    assert FaceRun(faces, _CANVAS)._evened(np.array([_SKIN], np.uint8), face).tolist() == [
        [list(colour) for colour in _APPROVED[light]]
    ]
    video = np.array([_SKIN], np.float32) / 255
    wanted = approved(video, face, np.array([11.0, 20.0]))
    np.testing.assert_allclose(wanted * 255, [_APPROVED[light]], atol=0.51)

    for transfer in ("pq", "hlg"):
        photo = np.rint(in_the_film(video, transfer) * 65535).astype(np.uint16)
        evened = FaceRun(faces, _CANVAS, transfer)._evened(photo, face) / 65535
        # In codes of 1024.
        assert np.abs(evened - in_the_film(wanted, transfer)).max() * 1023 <= 1, transfer
