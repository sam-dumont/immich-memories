"""Photos in a film with effects fill the screen around their faces, and no move cuts one.

The rule for the crop, the check of the whole move, the light background behind a photo that
can't fill the screen, and who gets this look: a film with effects whose look nobody wrote down.
"""

from __future__ import annotations

import colorsys
import itertools
import logging
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest

from immich_memories.analysis.dynamic.cut import SettledCut
from immich_memories.analysis.dynamic.saved import keep_dynamic_plan
from immich_memories.analysis.dynamic.step import DynamicStep
from immich_memories.analysis.facts.framing_target import (
    PictureFaces,
    Surroundings,
    film_presence,
)
from immich_memories.analysis.facts.subject_framing import FaceBox
from immich_memories.config.loader import Config
from immich_memories.config.models.render import DefaultsConfig
from immich_memories.photos.filled_look import filled_framing
from immich_memories.photos.ken_burns_moves import FilmSubject
from immich_memories.photos.light_background import light_background
from immich_memories.photos.photo_looks import framed_still, prepared_size, still_framing
from immich_memories.photos.renderer import (
    KenBurnsParams,
    cut_frame,
    frame_views,
    ken_burns_layers,
)
from immich_memories.photos.renderer import crop_window as view_at
from immich_memories.processing.screen_fill import (
    FILLED,
    FilmLook,
    ScreenShot,
    film_scale_mode,
    screen_use,
)
from tests.render_workers import with_worker

UPRIGHT = (1080, 1920)
PHONE = (3024, 4032)


def _face(x1, y1, x2, y2, who=None) -> FaceBox:
    return FaceBox(x1, y1, x2, y2, named=who is not None, person_id=who)


def _framing(
    *faces, picture=PHONE, canvas=UPRIGHT, seconds=4.0, key="a-still", film=None, presence=()
):
    return still_framing(
        key,
        PictureFaces(faces, frozenset({"child"}), frozenset(presence)),
        film or FilmSubject.PERSON,
        prepared_size(picture, FILLED, canvas, has_faces=bool(faces)),
        canvas,
        FILLED,
        fps=30,
        duration=seconds,
    )


def _worst_cut(framing, *faces) -> float:
    """The largest part of a face that is off the screen at any moment, crop and move together."""
    window, worst = framing.window, 0.0
    left, top, wide, high = (
        (window.left, window.top, window.width, window.height) if window else (0, 0, 1, 1)
    )
    for t in np.linspace(0, 1, 60):
        x, y, size = view_at(framing.params, float(t))
        seen = (left + (x - size / 2) * wide, top + (y - size / 2) * high)
        for face in faces:
            across, down = face.x2 - face.x1, face.y2 - face.y1
            worst = max(
                worst,
                (seen[0] - face.x1) / across,
                (face.x2 - seen[0] - size * wide) / across,
                (seen[1] - face.y1) / down,
                (face.y2 - seen[1] - size * high) / down,
            )
    return worst


def test_a_photo_fills_the_screen_around_its_face():
    face = _face(0.55, 0.3, 0.85, 0.55, "child")

    framing = _framing(face)

    assert framing.fills and framing.window.holds(face)
    assert framing.window.width == pytest.approx(0.75) and framing.window.height == 1


def test_a_small_face_far_behind_does_not_forbid_the_crop():
    near, far = _face(0.05, 0.3, 0.35, 0.6), _face(0.9, 0.2, 0.96, 0.29)
    same_size = _face(0.7, 0.2, 0.99, 0.5)

    assert _framing(near, far).fills
    assert not _framing(near, same_size).fills


def test_a_head_far_away_weighs_what_it_likely_is_and_not_its_box():
    near = _face(0.2, 0.2, 0.246, 0.28)
    patch = _face(0.8, 0.4, 0.842, 0.4625)
    far = replace(patch, likely_area=patch.area / 4)

    assert _framing(near, far, picture=(4032, 2688)).fills
    assert not _framing(near, patch, picture=(4032, 2688)).fills


def test_a_head_cut_by_the_photo_itself_asks_for_no_more_room_than_a_whole_one():
    """Shoulders that the photo's own edge cuts off were never there to lose."""
    face = _face(0.0, 0.25, 0.18, 0.43, "child")

    framing = _framing(face, picture=(4032, 3024))

    assert framing.fills and _worst_cut(framing, face) <= 0


def test_three_people_from_edge_to_edge_have_slim_bands_and_whole_heads():
    faces = (_face(0.14, 0.25, 0.32, 0.43), _face(0.43, 0.17, 0.66, 0.31))
    faces = (*faces, _face(0.65, 0.54, 0.80, 0.69, "child"))

    framing = _framing(*faces, picture=(3024, 4032))

    assert framing.window.width < 0.9 and _worst_cut(framing, *faces) <= 0


def test_two_people_close_up_fill_the_screen_when_both_faces_fit():
    faces = _face(0.10, 0.15, 0.48, 0.62), _face(0.47, 0.30, 0.82, 0.62, "child")

    framing = _framing(*faces, picture=(3024, 4032))

    assert framing.fills and _worst_cut(framing, *faces) <= 0.04


@pytest.mark.parametrize(
    ("faces", "canvas"),
    [
        pytest.param(
            (_face(0.035, 0.15, 0.53, 0.62), _face(0.495, 0.30, 0.82, 0.62, "child")),
            UPRIGHT,
            id="side by side in an upright film",
        ),
        pytest.param(
            (_face(0.05, 0.50, 0.40, 0.84), _face(0.52, 0.30, 0.82, 0.62)),
            (1920, 1080),
            id="one higher than the other in a wide film",
        ),
    ],
)
def test_no_face_gives_a_part_of_itself_to_fill_the_screen(faces, canvas):
    framing = _framing(*faces, canvas=canvas)

    assert _worst_cut(framing, *faces) <= 0.01
    # No more of the photo than they need, with the small zoom over it and a step of the search.
    along = "width" if canvas == UPRIGHT else "height"
    low, high = (0.035, 0.82) if canvas == UPRIGHT else (0.14, 0.84)
    assert not framing.fills
    assert getattr(framing.window, along) <= (high - low) * 1.05 + 0.03


def _crown(face: FaceBox) -> FaceBox:
    """The hair above a face box, on three heads in four."""
    high = face.y2 - face.y1
    return replace(face, y1=face.y1 - 0.5 * high, y2=face.y1)


def test_a_crop_between_two_faces_far_apart_keeps_the_crown_of_the_upper_one():
    """The face box ends at the brow: a crop could lose the hair for thinner bands."""
    upper, lower = _face(0.62, 0.17, 0.86, 0.35), _face(0.08, 0.62, 0.30, 0.79)

    framing = _framing(upper, lower, canvas=(1920, 1080))

    assert not framing.fills
    assert _worst_cut(framing, upper, lower, _crown(upper)) <= 0.02


@pytest.mark.parametrize("key", [f"still-{n}" for n in range(12)])
def test_the_move_comes_no_closer_than_the_crown(key):
    face = _face(0.33, 0.22, 0.67, 0.58)

    framing = _framing(face, key=key)

    assert framing.fills and _worst_cut(framing, face, _crown(face)) <= 1e-6


@pytest.mark.parametrize("key", [f"still-{n}" for n in range(12)])
def test_a_head_as_high_as_the_screen_still_leaves_the_photo_a_move(key):
    """The photo fills the screen, the face is whole, and of the crown only that goes for which
    the closest frame has no room."""
    face = _face(0.30, 0.35, 0.70, 0.65)
    crown = _crown(face)

    framing = _framing(face, canvas=(1920, 1080), key=key)

    closest = max(framing.params.zoom_start, framing.params.zoom_end)
    assert framing.fills and framing.window is not None and closest >= 1.04 - 1e-9
    no_room = (face.y2 - crown.y1 - framing.window.height / closest) / (crown.y2 - crown.y1)
    assert _worst_cut(framing, face) <= 1e-6
    assert _worst_cut(framing, crown) <= no_room + 0.01


def test_a_little_hair_is_no_reason_for_bands():
    """Two people just fit a wide screen, and a third of the upper one's crown doesn't."""
    lower, upper = _face(0.415, 0.42, 0.53, 0.635), _face(0.605, 0.225, 0.72, 0.455)

    framing = _framing(lower, upper, picture=(1800, 2000), canvas=(1920, 1080))

    assert framing.fills and _worst_cut(framing, lower, upper) <= 1e-6
    assert 0.1 < _worst_cut(framing, _crown(upper)) < 0.4


def test_most_of_the_hair_is_worth_bands():
    """The same two in a higher photo: a full screen would end at the upper one's brow."""
    lower, upper = _face(0.415, 0.42, 0.53, 0.635), _face(0.605, 0.225, 0.72, 0.455)

    framing = _framing(lower, upper, picture=(1800, 2400), canvas=(1920, 1080))

    assert not framing.fills and _worst_cut(framing, _crown(upper)) <= 0.2


def test_a_crown_the_photo_itself_cuts_off_costs_nothing():
    face = _face(0.35, 0.05, 0.65, 0.35)

    assert _framing(face).fills


def test_a_face_at_the_photo_s_own_edge_does_not_cost_the_others_their_place():
    """The small zoom goes towards the heads, so what it hides in the middle isn't lost."""
    edge, others = _face(0.0, 0.3, 0.10, 0.5), [_face(0.6, 0.3, 0.67, 0.44)]
    others += [_face(0.75, 0.3, 0.82, 0.44)]

    framing = _framing(edge, *others, picture=(4032, 2688))

    assert not framing.fills and all(framing.window.holds(face) for face in others)
    assert framing.window.holds(edge) and _worst_cut(framing, edge) <= 0.01


def test_several_small_faces_far_behind_do_not_add_up_to_a_large_one():
    front = _face(0.85, 0.3, 0.95, 0.5)
    behind = [_face(at, 0.3, at + 0.04, 0.38) for at in (0.05, 0.2, 0.35)]

    assert _framing(front, *behind).fills


def test_a_photo_with_nobody_in_it_is_cropped_at_its_centre():
    framing = _framing(film=FilmSubject.OTHER)

    assert framing.fills
    assert framing.window.left == pytest.approx(0.125)


def test_faces_that_can_not_all_fit_leave_bands_as_small_as_they_allow():
    left, right = _face(0.10, 0.4, 0.22, 0.6), _face(0.60, 0.4, 0.72, 0.6)

    framing = _framing(left, right, picture=(4032, 3024))

    assert not framing.fills and framing.window is not None
    assert framing.window.width < 0.9 and framing.window.height == 1
    assert framing.window.holds(left) and framing.window.holds(right)


@pytest.mark.parametrize("apart", [0.30, 0.32, 0.33])
def test_two_heads_a_screen_apart_are_not_cut_at_the_ears(apart):
    """Their face boxes just fit the screen's 0.375 of the width; their helmets do not."""
    size = 0.045
    left = _face(0.3, 0.3, 0.3 + size, 0.4)
    right = _face(0.3 + apart, 0.3, 0.3 + apart + size, 0.4)

    window = _framing(left, right, picture=(4032, 2688)).window

    for face in (left, right):
        helmet = _face(face.x1 - 0.4 * size, 0.2, face.x2 + 0.4 * size, 0.4)
        assert window.holds(helmet)


@pytest.mark.parametrize("width", [0.1, 0.2, 0.3, 0.37])
def test_one_person_fills_the_screen_however_close_up(width):
    """Shoulders wider than the screen can't be kept by any crop, so they ask for no bands."""
    face = _face(0.5 - width / 2, 0.2, 0.5 + width / 2, 0.7)

    framing = _framing(face, picture=(4032, 2688))

    assert framing.fills and framing.window.holds(face)


def test_no_thin_bands_for_a_sliver_of_a_shoulder():
    # The screen has 0.375 of the width. With their shoulders the first two
    # heads need 0.385, the others two thirds as much again.
    wide = (4032, 3024 * 8 // 9)
    first, second = _face(0.30, 0.3, 0.33, 0.4), _face(0.535, 0.3, 0.565, 0.4)
    too_far = _face(0.80, 0.3, 0.843, 0.4)

    framing = _framing(first, second, picture=wide)

    assert framing.fills and _worst_cut(framing, first, second) <= 0
    assert not _framing(first, too_far, picture=wide).fills


def _with_shoulders(face: FaceBox) -> FaceBox:
    aside = face.x2 - face.x1
    return replace(face, x1=face.x1 - aside, x2=face.x2 + aside)


@pytest.mark.parametrize("key", ["one", "two", "three", "four"])
def test_a_crop_does_not_run_through_somebodys_shoulders(key):
    """Two riders about a screen apart: their heads fit one, with their shoulders they don't."""
    faces = _face(0.40, 0.2, 0.43, 0.26), _face(0.74, 0.2, 0.77, 0.26)

    framing = _framing(*faces, picture=(4032, 2688), key=key, film=FilmSubject.OTHER)

    assert _worst_cut(framing, *map(_with_shoulders, faces)) <= 0


@pytest.mark.parametrize("key", [f"still-{n}" for n in range(12)])
def test_a_zoom_goes_as_far_as_leaves_the_shoulders_in_the_picture(key):
    faces = _face(0.34, 0.2, 0.40, 0.26), _face(0.74, 0.2, 0.80, 0.26)

    framing = _framing(*faces, key=key, film=FilmSubject.OTHER)

    zooms = framing.params.zoom_start, framing.params.zoom_end
    assert framing.fills and _worst_cut(framing, *map(_with_shoulders, faces)) <= 0
    assert max(zooms) / min(zooms) > 1.06


def test_a_group_keeps_everybody_however_many_they_are():
    """One child of seven is as large as the others: a share of the whole would let it go."""
    group = [_face(0.04 + 0.13 * n, 0.4, 0.11 + 0.13 * n, 0.5) for n in range(7)]

    framing = _framing(*group, picture=(4032, 3024))

    assert framing.window.holds(group[0]) and framing.window.holds(group[-1])


def test_a_small_face_counts_when_its_person_is_in_most_of_the_film():
    """A baby beside a face near the lens: a tenth of its size, and who the film is about."""
    near, baby = _face(0.55, 0.05, 0.95, 0.65), _face(0.05, 0.5, 0.19, 0.7, "baby")
    wide = (4032, 3024)

    assert not _framing(near, baby, picture=wide).window.holds(baby)
    assert _framing(near, baby, picture=wide, presence={("baby", 0.9)}).window.holds(baby)


def test_a_visitor_seen_once_keeps_the_weight_of_their_size():
    faces = (_face(0.1, 0.3, 0.3, 0.5, "baby"), _face(0.6, 0.3, 0.8, 0.5, "visitor"))
    seen = PictureFaces(faces, frozenset(), frozenset({("baby", 0.9), ("visitor", 0.01)}))

    assert [round(seen.weight(face), 2) for face in faces] == [1.0, 1.0]


def test_presence_is_the_part_of_the_film_each_person_is_in():
    def shot(*who):
        return SimpleNamespace(people=[SimpleNamespace(id=each) for each in who])

    film = [shot("a", "b"), shot("a", "a"), shot(), shot("a")]

    assert film_presence(film) == {"a": 0.75, "b": 0.25}
    assert film_presence([]) == {}


FACES = [
    (_face(0.02, 0.30, 0.45, 0.62), _face(0.55, 0.0, 0.98, 0.30), _face(0.35, 0.55, 0.85, 0.80)),
    (_face(0.24, 0.0, 0.64, 0.41), _face(0.45, 0.36, 0.85, 0.70, "child")),
    (_face(0.0, 0.0, 0.3, 0.3, "child"),),
    (_face(0.7, 0.75, 1.0, 1.0),),
    (_face(0.1, 0.1, 0.4, 0.3), _face(0.5, 0.7, 0.8, 0.9, "child")),
    (_face(0.0, 0.0, 1.0, 1.0),),
]


@pytest.mark.parametrize("canvas", [UPRIGHT, (1920, 1080), (1080, 1080)])
@pytest.mark.parametrize("picture", [PHONE, (4032, 3024), (2268, 4032)])
def test_a_quarter_of_a_face_at_most_is_gone_at_any_moment_of_the_move(picture, canvas):
    for faces, seconds, film in itertools.product(FACES, (2.0, 5.0), FilmSubject):
        for key in ("one", "two", "three", "four"):
            framing = _framing(
                *faces, picture=picture, canvas=canvas, seconds=seconds, key=key, film=film
            )
            assert _worst_cut(framing, *faces) <= 0.25, (faces, seconds, film, key)


def test_a_face_at_the_photo_s_own_edge_pulls_the_small_zoom_towards_it():
    framing = _framing(*FACES[0])

    assert framing.params.zoom_end > 1
    assert framing.params.pan_end[1] == pytest.approx(0)
    assert _worst_cut(framing, *FACES[0]) <= 0.01


@pytest.mark.parametrize("canvas", [(1280, 720), (1920, 1080), (3840, 2160), UPRIGHT])
@pytest.mark.parametrize("picture", [(320, 240), (683, 1024), (1600, 1200)])
@pytest.mark.parametrize("faces", [[], [_face(0.4, 0.3, 0.6, 0.5)], [_face(0.0, 0.0, 1.0, 1.0)]])
def test_a_photo_is_cropped_the_same_however_few_its_pixels(faces, picture, canvas):
    """Bands beside a small photo don't make it any sharper."""
    few = _framing(*faces, picture=picture, canvas=canvas)
    many = _framing(*faces, picture=(picture[0] * 8, picture[1] * 8), canvas=canvas)

    assert few.fills is many.fills
    assert (few.window.width, few.window.height) == pytest.approx(
        (many.window.width, many.window.height), abs=0.01
    )


def test_a_short_shot_travels_less_at_about_the_same_speed():
    face = _face(0.4, 0.3, 0.6, 0.5, "child")

    whole, half = _framing(face, seconds=4.0).params, _framing(face, seconds=2.0).params

    assert half.zoom_end == pytest.approx(whole.zoom_end**0.5)


@pytest.mark.parametrize("key", [f"still-{n}" for n in range(12)])
@pytest.mark.parametrize(
    "faces",
    [
        pytest.param([], id="nobody, so it drifts"),
        pytest.param([_face(0.4, 0.3, 0.6, 0.5, "child")], id="one face, closed in on"),
        pytest.param([_face(0.2, 0.02, 0.5, 0.25)], id="a face near the edge, zoomed in place"),
        pytest.param([_face(0.0, 0.3, 0.2, 0.5), _face(0.8, 0.3, 1.0, 0.5)], id="shown whole"),
    ],
)
def test_a_photo_moves_from_its_first_frame_to_its_last(key, faces):
    """A photo that stands still and only then moves looks like a fault: no part of its time is
    without movement, so it is moving as well when a join or a group hands it over."""
    params = _framing(*faces, key=key).params

    views = np.array([view_at(params, t) for t in np.linspace(0, 1, 11)])
    ways = np.abs(np.diff(views, axis=0)).max(axis=1)

    assert ways.sum() > 0.006
    assert ways[0] > 0.05 * ways.sum() and ways.min() > 0.05 * ways.sum()
    assert _framing(*faces, key=key).params == params


def test_the_drawn_frames_change_from_the_first_one_on():
    rows, columns = np.mgrid[0:600, 0:450]
    picture = ((np.sin(rows / 9) + np.cos(columns / 7) + 2) / 4).astype(np.float32)
    params = replace(_framing(_face(0.4, 0.3, 0.6, 0.5)).params, duration=2.0)
    layers = ken_burns_layers(np.dstack([picture] * 3), 180, 320, params)

    drawn = [cut_frame(layers, view) for view in itertools.islice(frame_views(layers, params), 7)]

    # A tenth of two seconds at 30 frames a second is six frames.
    steps = [float(np.abs(b - a).mean()) for a, b in itertools.pairwise(drawn)]
    assert min(steps) > 0
    assert np.abs(drawn[-1] - drawn[0]).mean() > 2 * steps[0]


# --- the background --------------------------------------------------------------------------


def _luma(rgb: np.ndarray) -> float:
    return float((rgb.reshape(-1, 3) @ np.array([0.2126, 0.7152, 0.0722])).mean())


def _night(size=(400, 300)) -> np.ndarray:
    picture = np.full((size[1], size[0], 3), (12, 14, 40), np.uint8)
    picture[:, : size[0] // 2] = (30, 10, 12)
    return picture


def test_the_background_of_a_night_photo_is_light_and_keeps_its_colours():
    background = light_background(_night(), (90, 160))

    assert background.shape == (160, 90, 3) and background.dtype == np.uint8
    assert _luma(background) > 100
    left, right = background[:, :20].mean(axis=(0, 1)), background[:, -20:].mean(axis=(0, 1))
    assert left[0] > left[2] and right[2] > right[0]


def test_an_hdr_photo_gets_the_background_its_sdr_version_gets():
    sdr = _night()
    shown = sdr.astype(np.float64) / 255
    light = np.where(shown <= 0.04045, shown / 12.92, ((shown + 0.055) / 1.055) ** 2.4)
    white = 203 / 1000
    hdr = np.rint(light * white * 65535).astype(np.uint16)

    background = light_background(hdr, (90, 160), linear_white=white).astype(np.float64)

    linear = background / 65535 / white
    back = np.where(linear <= 0.0031308, linear * 12.92, 1.055 * linear ** (1 / 2.4) - 0.055)
    assert np.abs(back * 255 - light_background(sdr, (90, 160))).mean() < 1.5


@pytest.mark.parametrize("colour", [(230, 150, 90), (120, 170, 235), (240, 220, 180)])
def test_a_colour_brighter_than_white_keeps_its_hue_in_the_background(colour):
    shown = np.array(colour) / 255
    light = np.where(shown <= 0.04045, shown / 12.92, ((shown + 0.055) / 1.055) ** 2.4)
    white = 1 / 8
    bright = np.rint(light * 4 * white * 65535).astype(np.uint16)
    photo = np.broadcast_to(bright, (240, 180, 3)).copy()

    linear = light_background(photo, (320, 180), linear_white=white)[90, 160] / 65535 / white

    back = np.where(linear <= 0.0031308, linear * 12.92, 1.055 * linear ** (1 / 2.4) - 0.055)
    assert colorsys.rgb_to_hsv(*back)[0] == pytest.approx(colorsys.rgb_to_hsv(*shown)[0], abs=0.02)


def test_the_background_stands_still_behind_the_moving_photo():
    canvas = (90, 160)
    faces = PictureFaces((_face(0.02, 0.3, 0.3, 0.9), _face(0.7, 0.3, 0.98, 0.9)))
    picture = _night((800, 600))
    still = framed_still(
        "a-still", picture, faces, FilmSubject.GROUP, canvas, FILLED, fps=10, duration=1.0
    )
    background = light_background(still.pixels, canvas)
    layers = ken_burns_layers(still.pixels, *canvas, still.params, scale_mode=still.fill)
    layers.backdrop = background

    frames = [cut_frame(layers, view) for view in frame_views(layers, still.params)]

    _, top, _, high = layers.window
    assert still.fill == "light" and top > 0
    for frame in frames:
        np.testing.assert_array_equal(frame[:top], background[:top])
        np.testing.assert_array_equal(frame[top + high :], background[top + high :])


def test_a_recoloured_photo_recolours_its_background_too():
    layers = ken_burns_layers(_night(), 90, 160, KenBurnsParams(), scale_mode="light")
    layers.backdrop = np.full((160, 90, 3), 100, np.uint8)

    assert (layers.recolored(lambda pixels: pixels + 1).backdrop == 101).all()


# --- who gets it -----------------------------------------------------------------------------


def _config(*, effects=True, worker=False, **defaults) -> Config:
    config = Config(defaults=DefaultsConfig(**defaults))
    config.effects.level = "auto" if effects else "off"
    if worker:
        with_worker(config)
    return config


def test_only_a_film_with_effects_and_no_written_look_gets_it():
    assert film_scale_mode(None, _config()) == FILLED
    assert film_scale_mode(None, _config(effects=False)) == "blur"
    assert film_scale_mode(None, _config(worker=True)) == "blur"
    assert film_scale_mode("blur", _config()) == "blur"
    assert film_scale_mode(None, _config(scale_mode="crop")) == "crop"


def test_a_written_blur_keeps_its_meaning_and_the_log_says_so(caplog):
    with caplog.at_level(logging.INFO):
        assert film_scale_mode(None, _config(scale_mode="blur")) == "blur"

    assert "defaults.scale_mode: blur" in caplog.text


def test_a_cut_made_without_effects_keeps_its_look_when_it_is_rendered_again(tmp_path):
    from immich_memories.generate import GenerationParams
    from immich_memories.generate_saved_cut import CutRenderRequest, _look

    params = GenerationParams(clips=[], output_path=tmp_path / "film.mp4", config=_config())
    params.editorial_attempt_dir = tmp_path

    assert _look(CutRenderRequest(), params) == "blur"
    keep_dynamic_plan(lambda: DynamicStep(1, ()), lambda: SettledCut((), 5.0), tmp_path)
    assert _look(CutRenderRequest(), params) == FILLED
    assert _look(CutRenderRequest(scale_mode="fit"), params) == "fit"


def test_the_screen_a_photo_fills_counts_its_crop():
    faces = PictureFaces((_face(0.10, 0.4, 0.22, 0.6), _face(0.60, 0.4, 0.72, 0.6)))
    look = FilmLook(FILLED)

    fills = screen_use(ScreenShot(*PHONE, still=True, asset_id="a"), UPRIGHT, look)
    bands = screen_use(ScreenShot(4032, 3024, still=True, asset_id="b", faces=faces), UPRIGHT, look)

    assert fills.filled == pytest.approx(1)
    whole = (1080 / 1920) / (4032 / 3024)
    assert whole < bands.filled < 1


@pytest.mark.parametrize(("known", "look"), [(True, FILLED), (False, "blur")])
def test_a_photo_whose_faces_nobody_could_read_stays_whole(tmp_path, monkeypatch, known, look):
    """Cropped as if nobody was in it, it could lose a face the read would have shown."""
    from immich_memories.generate import GenerationParams
    from immich_memories.generate_photos import render_photo_as_clip
    from immich_memories.photos import photo_pipeline
    from tests.conftest import make_clip

    class Library:
        def get_asset_faces(self, _asset_id):
            if known:
                return []
            raise OSError("gone")

        def download_asset(self, *_args): ...

    seen = []
    # WHY: the look is decided before anything is drawn; drawing a photo has its own tests.
    monkeypatch.setattr(
        photo_pipeline, "render_single_photo", lambda **asked: seen.append(asked["scale_mode"])
    )
    clip = make_clip("still")
    clip.asset.type = "IMAGE"
    params = GenerationParams(
        clips=[clip],
        output_path=tmp_path / "film.mp4",
        config=_config(),
        client=Library(),
        scale_mode=FILLED,
        output_resolution="1080p",
        output_orientation="portrait",
    )

    render_photo_as_clip(clip, params, tmp_path)

    assert seen == [look]


@pytest.mark.parametrize("look", ["blur", "fit", "faces", "crop", "auto"])
@pytest.mark.parametrize("effects", [True, False])
def test_a_chosen_look_wins_with_and_without_effects(look, effects):
    assert film_scale_mode(look, _config(effects=effects)) == look
    assert film_scale_mode(None, _config(effects=effects, scale_mode=look)) == look
    # For one film, over what the settings say.
    assert film_scale_mode(look, _config(effects=effects, scale_mode="fit")) == look


def test_a_cut_without_effects_fills_the_screen_when_that_is_asked(tmp_path):
    from immich_memories.generate import GenerationParams
    from immich_memories.generate_saved_cut import CutRenderRequest, _look

    params = GenerationParams(clips=[], output_path=tmp_path / "film.mp4", config=_config())
    params.editorial_attempt_dir = tmp_path

    assert _look(CutRenderRequest(scale_mode=FILLED), params) == FILLED


def test_a_render_worker_crops_by_the_faces_it_is_told():
    from immich_memories.processing.remote_render_plan import _worker_look

    assert _worker_look(FILLED) == "crop"
    assert _worker_look("fit") == "fit"


# --- where the crop goes ---------------------------------------------------------------------


def _wide(*faces: FaceBox):
    return filled_framing(
        "a-still", PictureFaces(faces), FilmSubject.OTHER, (6000, 4000), (1080, 1920),
        fps=30, duration=3.5,
    )  # fmt: skip


def _at(left: float, wide: float = 0.05, **known) -> FaceBox:
    return FaceBox(left, 0.2, left + wide, 0.2 + wide * 1.8, named=False, **known)


def test_the_crop_moves_to_what_somebody_rides_and_stays_as_large():
    alone = _wide(_at(0.4))
    rides = _wide(_at(0.4, outline=(0.4, 0.15, 0.72, 0.9)))

    assert alone.fills and rides.fills
    assert alone.window.left + alone.window.width < 0.7
    assert rides.window.left + rides.window.width > 0.7
    assert rides.window.left < 0.4


def test_what_somebody_rides_never_costs_part_of_a_face():
    window = _wide(_at(0.4, outline=(0.42, 0.15, 0.95, 0.9))).window

    assert window.left <= 0.4 and window.left + window.width > 0.9


@pytest.mark.parametrize("key", [f"still-{n}" for n in range(12)])
def test_the_move_never_loses_part_of_what_somebody_rides(key):
    """The head alone would leave room to come so close that a wheel falls off the screen."""
    around = (0.4, 0.15, 0.62, 0.9)
    rider = FaceBox(0.45, 0.17, 0.5, 0.26, named=False, outline=around)

    framing = _framing(rider, picture=(6000, 4000), key=key, film=FilmSubject.OTHER)

    assert framing.fills and _worst_cut(framing, FaceBox(*around, named=False)) <= 1e-6
    closest = max(framing.params.zoom_start, framing.params.zoom_end)
    assert closest > 1.2


@pytest.mark.parametrize("key", [f"still-{n}" for n in range(6)])
def test_people_from_edge_to_edge_still_move_and_keep_their_heads(key):
    """Their shoulders fill the width: a zoom that spared every bit of them would stand still."""
    faces = _face(0.06, 0.3, 0.22, 0.45), _face(0.56, 0.3, 0.72, 0.45)

    framing = _framing(*faces, key=key, film=FilmSubject.OTHER)

    zooms = framing.params.zoom_start, framing.params.zoom_end
    assert max(zooms) >= 1.04 - 1e-6 and _worst_cut(framing, *faces) <= 1e-6


def test_the_move_looks_down_from_a_head_whose_body_nobody_measured():
    """Only the head is known, and the rest of them is somewhere below it."""
    head = _face(0.42, 0.48, 0.45, 0.53)

    framing = _framing(head, picture=(4032, 2688), film=FilmSubject.OTHER)

    params = framing.params
    closest = params.pan_end if params.zoom_end > params.zoom_start else params.pan_start
    assert framing.fills and closest[1] == pytest.approx(1)


def test_somebody_smaller_at_the_edge_is_kept_whole_or_left_out_and_never_cut():
    for far in np.linspace(0.45, 0.9, 40):
        window = _wide(_at(0.35, wide=0.06), _at(far, wide=0.03)).window

        edge = window.left + window.width
        assert window.left <= 0.35 and (edge <= far + 1e-6 or edge >= far + 0.03 - 1e-6)


def test_two_people_as_large_are_both_kept():
    window = _wide(_at(0.3), _at(0.62)).window

    assert window.left < 0.3 and window.left + window.width > 0.67


def _with_opening(opening, *faces, look=FILLED, key="an-arch", film=FilmSubject.PERSON):
    """The approved arch's photo: upright, as a phone takes it, on an upright film."""
    return still_framing(
        key,
        PictureFaces(faces, frozenset({"child"}), opening=opening),
        film,
        prepared_size(PHONE, look, UPRIGHT, has_faces=bool(faces)),
        UPRIGHT,
        look,
        fps=30,
        duration=4.0,
    )


ARCH = _face(0.176, 0.1, 0.877, 0.6)


@pytest.mark.parametrize("film", [FilmSubject.PERSON, FilmSubject.OTHER])
@pytest.mark.parametrize("key", ["an-arch", "a-gate", "a-door", "a-ring", "a-cave", "a-tent"])
def test_a_photo_the_film_goes_through_is_cropped_around_its_opening(key, film):
    ordinary = _with_opening(None, key=key, film=film)
    framing = _with_opening(ARCH, key=key, film=film)

    # At its centre the photo loses the right side of the arch.
    assert ordinary.window.left + ordinary.window.width < 0.877
    left = (0.176 - framing.window.left) / framing.window.width
    right = (0.877 - framing.window.left) / framing.window.width
    assert framing.fills and left == pytest.approx(1 - right, abs=0.01)
    # The move never comes so close that a side of it leaves the screen.
    assert _worst_cut(framing, ARCH) < 1e-6
    # A calm move between the whole crop and a little closer, as in the approved clip.
    zooms = sorted((framing.params.zoom_start, framing.params.zoom_end))
    assert zooms[0] == 1 and 1.03 < zooms[1] < 1.08
    # On the middle of the picture, though the arch is above it: the horizon stays where it is.
    assert framing.params.pan_start[1] == framing.params.pan_end[1] == pytest.approx(0.5)


def test_somebody_in_the_photo_stays_what_the_crop_is_for():
    child = _face(0.05, 0.6, 0.2, 0.72, "child")

    assert _with_opening(ARCH, child) == _with_opening(None, child)


@pytest.mark.parametrize("opening", [_face(0.05, 0.1, 0.95, 0.6), _face(0.1, 0.1, 0.852, 0.6)])
def test_an_opening_the_screen_can_not_hold_leaves_the_photo_as_it_was(opening):
    assert _with_opening(opening) == _with_opening(None)


@pytest.mark.parametrize("look", ["blur", "fit", "crop", "auto"])
def test_a_look_somebody_chose_knows_no_opening(look):
    assert _with_opening(ARCH, look=look) == _with_opening(None, look=look)


def test_what_there_is_to_see_beside_an_opening_does_not_move_the_crop():
    aside = Surroundings((0.9, 0.0, 0.0, 0.1), (1.0,))

    def framed(around):
        faces = PictureFaces((), frozenset(), surroundings=around, opening=ARCH)
        size = prepared_size(PHONE, FILLED, UPRIGHT, has_faces=False)
        return still_framing(
            "an-arch", faces, FilmSubject.PERSON, size, UPRIGHT, FILLED, fps=30, duration=4.0
        )

    assert framed(aside) == framed(Surroundings())


WIDE_SCREEN = (1920, 1080)
WIDE_PHOTO = (4032, 3024)


def _of_a(thing, *, picture, canvas, seconds=4.0):
    shown = FaceBox(*thing, named=False, outline=thing)
    size = prepared_size(picture, FILLED, canvas, has_faces=False)
    faces = PictureFaces((), frozenset(), thing=shown)
    return still_framing(
        "a-thing", faces, FilmSubject.OTHER, size, canvas, FILLED, fps=30, duration=seconds
    )


@pytest.mark.parametrize(
    ("thing", "picture", "canvas"),
    [
        ((0.05, 0.4, 0.4, 0.8), WIDE_PHOTO, UPRIGHT),
        ((0.65, 0.4, 0.98, 0.8), WIDE_PHOTO, UPRIGHT),
        ((0.2, 0.05, 0.8, 0.4), PHONE, WIDE_SCREEN),
        ((0.2, 0.62, 0.8, 0.95), PHONE, WIDE_SCREEN),
    ],
    ids=["left", "right", "top", "bottom"],
)
def test_a_photo_of_a_thing_fills_the_screen_around_it(thing, picture, canvas):
    framing = _of_a(thing, picture=picture, canvas=canvas)

    assert framing.fills
    assert _worst_cut(framing, FaceBox(*thing, named=False)) <= 0.01


@pytest.mark.parametrize(
    ("thing", "picture", "canvas"),
    [
        ((0.05, 0.3, 0.95, 0.7), WIDE_PHOTO, UPRIGHT),
        ((0.3, 0.05, 0.7, 0.95), PHONE, WIDE_SCREEN),
    ],
    ids=["a long one on an upright film", "a tall one on a wide film"],
)
def test_a_thing_that_does_not_fit_the_screen_stays_whole(thing, picture, canvas):
    framing = _of_a(thing, picture=picture, canvas=canvas)

    assert not framing.fills
    assert _worst_cut(framing, FaceBox(*thing, named=False)) <= 0.06


def test_a_photo_of_nothing_in_particular_fills_the_screen():
    size = prepared_size(WIDE_PHOTO, FILLED, UPRIGHT, has_faces=False)

    framing = still_framing(
        "a-view", PictureFaces((), frozenset()), FilmSubject.OTHER, size, UPRIGHT, FILLED,
        fps=30, duration=4.0,
    )  # fmt: skip

    assert framing.fills


def test_the_crop_leaves_the_hat_on():
    """On a wide film the screen is as high as the head with the hat, and not much more."""
    bare = _face(0.35, 0.45, 0.65, 0.68, "child")
    hat = replace(bare, crown=0.26)
    whole = replace(hat, y1=0.26)

    kept, unknown = (
        _framing(face, canvas=WIDE_SCREEN, picture=(4032, 4032)) for face in (hat, bare)
    )

    assert _worst_cut(kept, whole) <= 0.01 < _worst_cut(unknown, whole)


def _of_people_and(thing, *faces, picture, canvas=WIDE_SCREEN):
    shown = FaceBox(*thing, named=False, outline=thing) if thing else None
    size = prepared_size(picture, FILLED, canvas, has_faces=True)
    seen = PictureFaces(faces, frozenset(), thing=shown)
    return still_framing(
        "with-a-thing", seen, FilmSubject.OTHER, size, canvas, FILLED, fps=30, duration=4.0
    ).window


def test_what_hangs_on_people_stays_on_a_wide_screen():
    """Three heads in the middle, and what they show off on their chests."""
    faces = [_face(x, 0.42, x + 0.1, 0.59) for x in (0.36, 0.52, 0.72)]

    window = _of_people_and(None, *faces, picture=WIDE_PHOTO)

    assert window.height == pytest.approx(0.75)  # no band for it
    assert window.top + window.height > 0.9
    assert all(window.holds(face) for face in faces)


def test_a_few_small_faces_do_not_make_the_main_thing_go():
    """People at the foot of a tower: it is what the photo was taken of."""
    tower, small = (0.3, 0.1, 0.7, 0.62), _face(0.48, 0.56, 0.51, 0.59)

    kept = _of_people_and(tower, small, picture=(3600, 3600))

    assert kept.top <= 0.12 and kept.top + kept.height >= 0.6
    assert kept.holds(small)


def test_a_tower_taller_than_the_screen_moves_the_crop_without_adding_bands():
    tower, small = (0.3, 0.1, 0.7, 0.62), _face(0.48, 0.56, 0.51, 0.59)

    before = _of_people_and(None, small, picture=PHONE)
    kept = _of_people_and(tower, small, picture=PHONE)

    assert kept.height == pytest.approx(before.height)
    assert kept.top < before.top
    assert kept.holds(small)


def test_a_thing_that_is_the_people_themselves_adds_nothing():
    face = _face(0.35, 0.3, 0.6, 0.5)
    body = (0.3, 0.25, 0.7, 0.9)

    assert _of_people_and(body, face, picture=PHONE) == _of_people_and(None, face, picture=PHONE)


def test_a_body_below_a_close_face_makes_no_bands():
    """What they wear can't fit under a head this large: then the head decides, as ever."""
    close = _face(0.2, 0.18, 0.65, 0.56)

    window = _of_people_and(None, close, picture=PHONE)

    assert window.height == pytest.approx(PHONE[0] / PHONE[1] / (16 / 9), abs=0.01)
    assert window.holds(close)


def test_moving_a_crop_towards_the_waist_keeps_a_subject_it_already_held():
    face = _face(0.35, 0.4, 0.55, 0.6)
    subject = (0.1, 0.20, 0.9, 0.8)

    window = _of_people_and(subject, face, picture=WIDE_PHOTO)

    assert window.holds(face)
    assert window.holds(FaceBox(*subject, named=False))
    assert window.height == pytest.approx(0.75)
    assert window.top == pytest.approx(subject[1])


def test_a_tighter_waist_crop_cannot_cut_off_what_someone_rides():
    subject = (0.2, 0.15, 0.8, 0.75)
    rider = replace(_face(0.45, 0.15, 0.5, 0.2, "rider"), outline=subject, crown=0.1)

    window = _of_people_and(subject, rider, picture=(800, 1000))

    assert window.holds(rider)
    assert window.holds(FaceBox(*subject, named=False))
