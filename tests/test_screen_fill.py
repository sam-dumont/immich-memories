"""An automatic orientation is the one in which the cut's pictures fill more of the screen."""

from __future__ import annotations

from dataclasses import replace

import pytest

from immich_memories.analysis.facts.framing_target import PictureFaces
from immich_memories.analysis.facts.subject_framing import FaceBox
from immich_memories.photos.ken_burns_moves import FilmSubject
from immich_memories.photos.photo_looks import prepared_size, still_framing
from immich_memories.processing.output_canvas import resolve_output_canvas
from immich_memories.processing.screen_fill import (
    FILLED,
    NEAR_EQUAL,
    FilmLook,
    ScreenShot,
    filling_orientation,
    screen_use,
)

HD = (1920, 1080)
TALL, WIDE = (3024, 4032), (3840, 2160)


def _photo(size=TALL, seconds=3.0, **values) -> ScreenShot:
    return ScreenShot(*size, seconds, still=True, **values)


def _video(size=WIDE, seconds=3.0) -> ScreenShot:
    return ScreenShot(*size, seconds)


def _turned(shots, look="blur", fallback="landscape", subjects=()) -> str:
    return filling_orientation(shots, HD, FilmLook(look, subjects), fallback)


def test_long_landscape_videos_outweigh_more_portrait_photos():
    # A real month film: 8 portrait shots against 6 landscape ones, the landscape ones
    # videos holding half of the film. Counted, it turned portrait.
    shots = [_photo(seconds=30.1 / 8) for _ in range(8)] + [_video(seconds=30.8 / 6)] * 6

    assert _turned(shots) == "landscape"
    assert _turned(shots, fallback="portrait") == "landscape"


def test_long_portrait_videos_outweigh_more_landscape_photos():
    shots = [_photo((4032, 3024))] * 8 + [_video((2160, 3840), 6.0)] * 6

    assert _turned(shots) == "portrait"


@pytest.mark.parametrize("fallback", ["landscape", "portrait"])
def test_a_tie_keeps_the_fallback(fallback):
    assert _turned([_video(), _video((2160, 3840))], fallback=fallback) == fallback
    assert _turned([_photo((3000, 3000))], fallback=fallback) == fallback
    assert _turned([], fallback=fallback) == fallback
    assert _turned([ScreenShot(0, 0)], fallback=fallback) == fallback


def test_a_difference_inside_the_margin_is_a_tie():
    # One 16:9 video fills 68 points more of a landscape screen than of a portrait one.
    gain = 1 - (9 / 16) ** 2

    def film(lead):
        # ``lead`` is by how much landscape fills more, over ten seconds.
        extra = lead * 10 / gain
        return [_video(seconds=5 + extra / 2), _video((2160, 3840), 5 - extra / 2)]

    assert _turned(film(NEAR_EQUAL * 0.9), fallback="portrait") == "portrait"
    assert _turned(film(NEAR_EQUAL * 1.1), fallback="portrait") == "landscape"


@pytest.mark.parametrize(("size", "orientation"), [(WIDE, "landscape"), ((2160, 3840), "portrait")])
@pytest.mark.parametrize("look", ["blur", "fit", "crop", "auto"])
def test_a_one_shot_film_takes_its_shot_s_shape(size, orientation, look):
    for shot in (_video(size), _photo(size)):
        for fallback in ("landscape", "portrait"):
            assert _turned([shot], look, fallback) == orientation


def test_cropped_photos_that_fill_both_screens_go_where_less_is_cut_away():
    # Under `crop` a photo fills either canvas: 4:3 loses a quarter on its own shape and
    # 58 % on the other.
    assert _turned([_photo()] * 3 + [_photo((4032, 3024))] * 2, "crop") == "portrait"
    assert _turned([_photo()] * 2 + [_photo((4032, 3024))] * 3, "crop", "portrait") == "landscape"
    own = screen_use(_photo(), (1080, 1920), FilmLook("crop"))
    other = screen_use(_photo(), HD, FilmLook("crop"))
    assert (own.filled, own.cut) == pytest.approx((1.0, 0.25))
    assert (other.filled, other.cut) == pytest.approx((1.0, 1 - 81 / 192))


def test_a_video_is_never_cropped_so_its_bands_count_under_crop():
    # The photos fill either screen; the one video fills only its own shape.
    assert _turned([_photo()] * 8 + [_video(seconds=6.0)], "crop") == "landscape"


def _faces(*boxes, subject=None) -> PictureFaces:
    faces = tuple(
        FaceBox(*box, named=True, person_id=str(index)) for index, box in enumerate(boxes)
    )
    return PictureFaces(faces, frozenset({subject} if subject else ()))


def test_a_crop_that_would_cut_a_face_is_not_counted_as_filling():
    # Two people, one at the top and one at the bottom of a portrait photo.
    apart = _faces((0.4, 0.1, 0.6, 0.2), (0.4, 0.8, 0.6, 0.9))
    photo = _photo(faces=apart)

    assert screen_use(photo, HD, FilmLook("crop")).filled == pytest.approx(27 / 64)
    # A film about one of them is framed on that person alone, so its crop fills.
    about = replace(photo, faces=_faces((0.4, 0.1, 0.6, 0.2), (0.4, 0.8, 0.6, 0.9), subject="0"))
    assert screen_use(about, HD, FilmLook("crop", ("Kit",))).filled == 1.0


def test_auto_crops_only_the_photos_with_faces():
    look = FilmLook("auto")
    face = _faces((0.45, 0.4, 0.55, 0.5))

    assert screen_use(_photo(faces=face), HD, look).filled == 1.0
    assert screen_use(_photo(), HD, look).filled == pytest.approx(27 / 64)


def test_a_photo_with_too_few_pixels_for_the_crop_keeps_its_bands():
    assert screen_use(_photo((900, 1200)), HD, FilmLook("crop")).filled == pytest.approx(27 / 64)


def test_the_resolved_canvas_weighs_the_shots_and_leaves_an_explicit_one_alone():
    shots = [_photo()] * 3 + [_video(seconds=20.0)]
    asked = {
        "resolution": "1080p",
        "configured_resolution": (1080, 1920),
        "clips": shots,
        "shots": shots,
    }

    assert resolve_output_canvas(orientation="auto", **asked).orientation == "landscape"
    assert resolve_output_canvas(orientation="portrait", **asked).orientation == "portrait"
    assert resolve_output_canvas(orientation="square", **asked).orientation == "square"


def test_a_crown_the_crop_keeps_does_not_turn_the_film():
    """The picture shows more for a whole head, and the film's shape is voted as if it didn't."""
    faces = _faces((0.62, 0.17, 0.86, 0.35), (0.08, 0.62, 0.30, 0.79))
    photo, canvas = _photo((3024, 4032), faces=faces), (1920, 1080)
    size = prepared_size((3024, 4032), FILLED, canvas, has_faces=True)

    def kept(crowns: bool) -> float:
        framing = still_framing(
            "", faces, FilmSubject.OTHER, size, canvas, FILLED, fps=30, duration=1, crowns=crowns
        )
        assert framing.window is not None
        return framing.window.height

    voted = 1 - screen_use(photo, canvas, FilmLook(FILLED)).cut

    assert voted == pytest.approx(kept(crowns=False))
    assert kept(crowns=True) > voted + 0.02
