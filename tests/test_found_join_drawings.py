"""The joins that go through something in the pictures: where the next shot shows, and when."""

from __future__ import annotations

import logging
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from immich_memories.photos.ken_burns_moves import FilmSubject, PictureFaces
from immich_memories.photos.photo_looks import framed_still
from immich_memories.photos.renderer import ken_burns_frames, ken_burns_layers
from immich_memories.photos.still_place import StillPlace
from immich_memories.processing.assembly_config import AssemblyClip
from immich_memories.processing.drawn_joins import (
    CROSSING,
    OPENING,
    PLACED_JOINS,
    WHIP,
    DrawnJoin,
    played_join,
)
from immich_memories.processing.film_light import as_film
from immich_memories.processing.join_canvas import Canvas
from immich_memories.processing.join_places import with_places
from immich_memories.processing.join_views import FittedPicture, ShotView, View
from tests.integration.features.hdr_films import HLG, PQ, STANDARD, light_of, lightness

SIZE = (320, 180)
FULL = ShotView(FittedPicture(1.0, 1.0), 0.0)
BOX = [(0.3, 0.2), (0.7, 0.2), (0.7, 0.8), (0.3, 0.8)]
LEVEL = {"horizon": (0.5, 0.5), "next_horizon": (0.5, 0.5)}
POLE = [(-20, (1.1, 1.1), (1.2, 1.2)), (20, (-0.2, -0.2), (-0.1, -0.1))]


def _flat(colour):
    return np.full((SIZE[1], SIZE[0], 3), colour, np.uint8)


def _frames(kind, before, after, places=(FULL, FULL), **options):
    join = played_join(DrawnJoin(kind, "next", {"places": places, **options}), Canvas(*SIZE, 30.0))
    assert join is not None
    return {
        n - join.before: join.draw(before, after, n, np.empty_like(before)).copy()
        for n in range(join.before + join.after)
    }


# --- through an outline ----------------------------------------------------------------------


def test_the_next_shot_is_behind_the_opening_and_nowhere_else():
    frames = _frames(OPENING, _flat((200, 0, 0)), _flat((0, 0, 200)), outline=BOX)

    # There half a second before the cut, while the wall around it is still there.
    assert frames[-14][90, 160, 2] > 190 and frames[-14][90, 160, 0] < 5
    assert frames[-14][8, 8, 0] > 190 and frames[-14][8, 8, 2] < 5
    assert np.abs(frames[31].astype(int) - (0, 0, 200)).max() <= 1


def test_the_photo_stands_still_while_the_camera_goes_in():
    options = {"places": (FULL, FULL), "outline": BOX}
    join = played_join(DrawnJoin(OPENING, "next", options), Canvas(*SIZE, 30.0))
    still, moved, after = _flat(60), _flat((0, 255, 0)), _flat(0)
    join.draw(still, after, 1, np.empty_like(still))

    late = join.draw(moved, after, 5, np.empty_like(still))

    assert late[5, 5].max() <= 61


def _wall_at(frame):
    return int((frame[90, :160, 0] > 40).sum())


def test_the_camera_goes_in_without_a_rush():
    frames = _frames(OPENING, _flat((200, 0, 0)), _flat((0, 0, 200)), outline=BOX)
    # How far the wall is from the middle says how near the camera is.
    walls = [_wall_at(frames[at]) for at in sorted(frames)]
    near = [(160 - wall) / 64 for wall in walls if 2 < wall < 100]

    each_second = [(late / early) ** 5 for early, late in zip(near, near[6:], strict=False)]
    assert 1.5 < max(each_second) < 3.5


def test_the_ground_that_goes_on_through_the_opening_has_no_edge():
    drawn = [
        _frames(OPENING, _flat((200, 0, 0)), _flat((0, 0, 200)), outline=BOX, **floor)[-20]
        for floor in ({}, {"floor": True})
    ]

    steps = [np.abs(np.diff(frame[90:, 160, 2].astype(int))).max() for frame in drawn]
    assert steps[1] < 0.3 * steps[0]


def test_each_view_keeps_its_own_light():
    frames = _frames(OPENING, _flat(200), _flat(140), outline=BOX)
    inside = [int(frames[at][90, 160, 0]) for at in sorted(frames)]

    # From the one to the other and never past either: no glare, and nothing sinks afterwards.
    assert inside == sorted(inside, reverse=True)
    assert 139 <= inside[-1] <= 141 and 199 <= inside[0] <= 201
    assert {int(frames[at][90, 160, 0]) for at in range(-13, 32)} <= {139, 140, 141}
    assert frames[-20][8, 8, 0] >= 199


def _filled(video, transfer, semi_planar):
    """A frame that is one colour, given as ordinary video has it: 8 bits, or an HDR film's 10."""
    kind, unit, shift = np.uint8, 1, 1
    red, blue = 0.2126, 0.0722
    if transfer is not None:
        kind, unit, shift = np.uint16, 4, 64 if semi_planar else 1
        red, blue = 0.2627, 0.0593
    r, g, b = as_film(np.array(video, float), transfer)
    luma = red * r + (1 - red - blue) * g + blue * b
    colours = [(b - luma) / (2 * (1 - blue)), (r - luma) / (2 * (1 - red))]
    y, cb, cr = (round(v * unit) for v in (16 + 219 * luma, *(128 + 224 * c for c in colours)))
    size = SIZE[0] * SIZE[1]
    chroma = np.tile([cb, cr], size // 4) if semi_planar else np.repeat([cb, cr], size // 4)
    return (np.concatenate([np.full(size, y), chroma]) * shift).astype(kind)


def _light_in_the_middle(frame, transfer, semi_planar):
    """How light the middle of a frame looks on a screen, from 0 to 100."""
    size, (wide, high) = SIZE[0] * SIZE[1], SIZE
    chroma = frame[size:].reshape((-1, 2) if semi_planar else (2, -1))
    chroma = chroma if semi_planar else chroma.T
    at = high // 4 * (wide // 2) + wide // 4
    codes = np.array([frame[high // 2 * wide + wide // 2], *chroma[at]], float)
    if transfer is None:
        return lightness(float(light_of(codes * 4, STANDARD)))
    codes = codes / 64 if semi_planar else codes
    return lightness(float(light_of(codes, {"pq": PQ, "hlg": HLG}[transfer])))


_DARK, _LIGHT = (0.06, 0.06, 0.06), (0.9, 0.9, 0.9)
_ROOM, _SNOW = (0.16, 0.14, 0.12), (0.98, 0.98, 0.98)
_BLUE, _YELLOW = (0.1, 0.2, 0.6), (0.9, 0.7, 0.2)


@pytest.mark.parametrize("semi_planar", [False, True], ids=["planar", "p010"])
@pytest.mark.parametrize("transfer", ["pq", "hlg"])
@pytest.mark.parametrize(
    ("before", "after"),
    [(_DARK, _LIGHT), (_ROOM, _SNOW), (_BLUE, _YELLOW)],
    ids=["dark to light", "a dark room to snow", "blue to yellow"],
)
def test_the_views_change_over_in_an_hdr_film_as_in_an_ordinary_one(
    before, after, transfer, semi_planar
):
    def middles(curve, packed):
        canvas = Canvas(*SIZE, 30.0, packed, curve)
        options = {"places": (FULL, FULL), "outline": BOX, "seed": 3}
        join = played_join(DrawnJoin(OPENING, "next", options), canvas)
        one, two = (_filled(colour, curve, packed) for colour in (before, after))
        drawn = (join.draw(one, two, join.before + at, np.empty_like(one)) for at in range(-36, 32))
        return np.array([_light_in_the_middle(frame, curve, packed) for frame in drawn])

    ordinary, hdr = middles(None, False), middles(transfer, semi_planar)

    assert np.ptp(ordinary) > 20
    # A strong colour is a little lighter or darker in HLG by itself: that isn't the join's.
    off = np.abs(hdr - ordinary)
    assert off.max() < max(off[0], off[-1]) + 1.5, np.c_[ordinary, hdr].round(1)


def test_nobody_vanishes_from_the_opening():
    def drawn(box):
        options = {"places": (FULL, FULL), "outline": BOX, "people": [box]}
        return played_join(DrawnJoin(OPENING, "next", options), Canvas(*SIZE, 30.0))

    assert drawn((0.4, 0.3, 0.6, 0.7)) is None
    # Beside it: they pass by with the wall.
    assert drawn((0.0, 0.9, 0.2, 1.0)) is not None


@pytest.mark.parametrize("banded", [0, 1], ids=["the first picture", "the next one"])
def test_a_picture_with_a_band_beside_it_is_not_gone_through(banded):
    places = [FULL, FULL]
    places[banded] = ShotView(FittedPicture(3 / 4, 16 / 9), 0.0)
    options = {"places": tuple(places), "outline": BOX}

    assert played_join(DrawnJoin(OPENING, "next", options), Canvas(*SIZE, 30.0)) is None


@pytest.mark.parametrize(
    ("left", "whole"), [(-0.3, True), (-0.32, True), (-0.36, False), (-0.2, False)]
)
def test_an_opening_the_frame_cuts_off_is_not_gone_through(left, whole):
    """The frame shows a part of the photo: the whole opening has to be on it."""

    class Cropped:
        def at(self, _seconds):
            return View(left, 0.0, 1.36, 1.0)

    outline = [(0.24, 0.2), (0.94, 0.2), (0.94, 0.8), (0.24, 0.8)]
    options = {"places": (ShotView(Cropped(), 0.0), FULL), "outline": outline}

    drawn = played_join(DrawnJoin(OPENING, "next", options), Canvas(*SIZE, 30.0))

    assert (drawn is not None) == whole


@pytest.mark.parametrize("size", [(180, 320), (720, 1280)])
@pytest.mark.parametrize("sill", [(0.625, 0.625), (0.63, 0.62), (0.62, 0.63), (0.622, 0.628)])
def test_the_camera_goes_in_through_the_middle_of_a_wide_opening(sill, size):
    """Nearly every point of such an arch needs the same zoom, as its sill is what is in the way.

    A hair's difference in the outline chose between them, from one edge to the other.
    """
    turns = np.linspace(np.pi, 0, 40)
    curve = np.c_[0.5 + 0.47 * np.cos(turns), 0.34 - 0.24 * np.sin(turns)]
    arch = [*curve.tolist(), (0.97, sill[1]), (0.03, sill[0])]
    line = {"horizon": (0.46, 0.46), "next_horizon": (0.46, 0.46)}
    options = {"places": (FULL, FULL), "outline": arch, **line}
    join = played_join(DrawnJoin(OPENING, "next", options), Canvas(*size, 30.0))
    assert join is not None
    wall, inside = (np.full((size[1], size[0], 3), colour, np.uint8) for colour in (200, 0))

    seen = join.draw(wall, inside, join.before - 16, np.empty_like(wall))

    # Both shoulders of the arch have left the frame: from an edge, one of them stays.
    assert seen[: size[1] // 3].max() < 60


@pytest.mark.parametrize(("left", "gone_through"), [(0.152, True), (0.125, True), (0.05, False)])
def test_an_upright_arch_like_the_approved_one_is_gone_through(left, gone_through):
    """An arch off the middle of an upright photo, which the film crops: around it, or past it."""
    arch = [(0.18, 0.62), (0.18, 0.33), (0.26, 0.18), (0.45, 0.1), (0.62, 0.1)]
    arch += [(0.79, 0.18), (0.87, 0.33), (0.87, 0.62)]
    cropped = View(-left / 0.75, 0.0, 1 / 0.75, 1.0)
    options = {
        "places": (lambda _at: cropped, FULL),
        "outline": arch,
        "horizon": (0.457, 0.457),
        "next_horizon": (0.415, 0.415),
        "seed": 5,
    }

    join = played_join(DrawnJoin(OPENING, "next", options), Canvas(108, 192, 30.0))

    assert (join is not None) == gone_through


def test_an_opening_that_would_rush_at_the_viewer_is_left_alone():
    ring = [(0.45, 0.4), (0.55, 0.4), (0.55, 0.6), (0.45, 0.6)]
    options = {"places": (FULL, FULL), "outline": ring}

    assert played_join(DrawnJoin(OPENING, "next", options), Canvas(*SIZE, 30.0)) is None


def _seascape(horizon, sky, sea):
    picture = _flat(sky)
    picture[round(horizon * SIZE[1]) :] = sea
    return picture


def _horizon_of(frame):
    # Between the walls above and below the door, which are a stronger line than the sea's.
    light = frame[45:135, 160].astype(int).sum(axis=1)
    return 46 + int(np.abs(np.diff(light)).argmax())


def test_the_horizon_stays_where_it_is_from_one_picture_to_the_next():
    before = _seascape(0.5, (200, 210, 230), (60, 90, 120))
    inside = np.zeros(before.shape[:2], bool)
    inside[36:144, 96:224] = True
    before[~inside] = 10
    after = _seascape(0.35, (120, 160, 250), (30, 60, 90))
    horizons = {"horizon": (0.5, 0.5), "next_horizon": (0.35, 0.35)}

    frames = _frames(OPENING, before, after, outline=BOX, **horizons)

    assert {at: _horizon_of(frames[at]) for at in (-38, -25, -16, -12)} == pytest.approx(
        dict.fromkeys((-38, -25, -16, -12), 90), abs=2
    )
    assert _horizon_of(frames[31]) == pytest.approx(63, abs=2)
    # The walls pass by: what was beside the door is gone once the camera is through.
    assert frames[-38][90, 20].max() < 40 and frames[10][90, 20].max() > 60


def test_a_tilted_horizon_comes_in_as_the_first_one_lies():
    level = {"horizon": (0.5, 0.5), "next_horizon": (0.45, 0.55)}
    after = _flat((120, 160, 250))
    for x in range(SIZE[0]):
        after[round((0.45 + 0.1 * x / SIZE[0]) * SIZE[1]) :, x] = (30, 60, 90)

    frames = _frames(OPENING, _seascape(0.5, 200, 80), after, outline=BOX, **level)

    ends = [
        int(np.abs(np.diff(frames[-12][:, x].astype(int).sum(axis=1))).argmax()) for x in (30, 290)
    ]
    assert abs(ends[0] - ends[1]) <= 2


@pytest.mark.parametrize(
    "wrong",
    [
        {"horizon": (0.05, 0.05)},
        {"next_horizon": (0.98, 0.98)},
        {"outline": BOX[:2]},
        {"outline": [(0.5, 0.5), (0.501, 0.5), (0.5, 0.501)]},
        {"outline": [(x + 5, y) for x, y in BOX]},
        {"places": None},
    ],
    ids=["horizon outside", "horizons far apart", "no outline", "tiny", "off", "no place"],
)
def test_what_can_not_be_gone_through_leaves_a_plain_cut_and_says_so(wrong, caplog):
    options = {"places": (FULL, FULL), "outline": BOX, **LEVEL, **wrong}

    with caplog.at_level(logging.WARNING):
        assert played_join(DrawnJoin(OPENING, "next", options), Canvas(*SIZE, 30.0)) is None
    assert len(caplog.records) == 1


# --- behind what crosses the lens ------------------------------------------------------------


@pytest.mark.parametrize("mirrored", [False, True], ids=["to the left", "to the right"])
def test_the_next_shot_is_only_behind_what_crosses_the_lens(mirrored):
    track = [(at, *(tuple(1 - x for x in edge) if mirrored else edge for edge in edges))
             for at, *edges in POLE]  # fmt: skip
    before = _flat((200, 0, 0))
    # At the cut the thing is from 0.45 to 0.55 of the frame.
    before[:, 144:176] = (0, 200, 0)
    frame = _frames(CROSSING, before, _flat((0, 0, 200)), track=track)[0]

    front, back = (300, 20) if mirrored else (20, 300)
    assert np.array_equal(frame[90, front], (200, 0, 0))
    assert np.array_equal(frame[90, 160], (0, 200, 0)) or frame[90, 160, 1] > 180
    assert np.array_equal(frame[90, back], (0, 0, 200))
    # None of the first shot is left behind the thing.
    behind = frame[90, :150, 0] if mirrored else frame[90, 170:, 0]
    assert behind.max() < 20


@pytest.mark.parametrize(
    "track", [[], POLE[:1], [POLE[0], (10, (0.4, 0.4), (0.5, 0.5))], [(0, (1,), (2,))] * 2, "x"]
)
def test_what_does_not_pass_the_whole_picture_leaves_a_plain_cut(track):
    options = {"places": (FULL, FULL), "track": track}

    assert played_join(DrawnJoin(CROSSING, "next", options), Canvas(*SIZE, 30.0)) is None


# --- where the film shows a picture ----------------------------------------------------------


@pytest.mark.parametrize("look", ["blur", "crop"])
@pytest.mark.parametrize("size", [(600, 900), (900, 600), (960, 540)])
def test_a_point_of_a_still_is_where_the_renderer_drew_it(look, size):
    picture = np.zeros((size[1], size[0], 3), np.uint8)
    x, y = 0.45, 0.56
    left, top = round(x * size[0]), round(y * size[1])
    picture[top - 8 : top + 8, left - 8 : left + 8] = 255
    faces = PictureFaces()
    still = framed_still(
        "a-still", picture, faces, FilmSubject.OTHER, SIZE, look, fps=30, duration=2.0
    )
    place = StillPlace.of(still, SIZE)

    layers = ken_burns_layers(still.pixels, *SIZE, still.params)
    frames = list(ken_burns_frames(layers, still.params))
    for n in (0, 20, 59):
        light = np.where(frames[n][..., 0] > 128, frames[n][..., 0], 0).astype(float)
        down, across = np.mgrid[0 : SIZE[1], 0 : SIZE[0]] + 0.5
        seen = np.array([(light * across).sum(), (light * down).sum()]) / light.sum()
        told = place.at(n / 30).onto(np.array([[left / size[0], top / size[1]]]), SIZE)[0]
        assert seen == pytest.approx(told, abs=1.0)


def _shots(kind, **changes):
    options = {"outline": BOX, "track": POLE, **LEVEL}
    first = AssemblyClip(
        Path("a.mp4"), 3.0, asset_id="a", is_photo=kind != CROSSING, place=FULL.place,
        tail_reach=1.0, drawn_join=DrawnJoin(kind, "b", options),
    )  # fmt: skip
    return [replace(first, **changes), AssemblyClip(Path("b.mp4"), 3.0, asset_id="b", input_seek=1)]


@pytest.mark.parametrize("kind", sorted(PLACED_JOINS))
def test_a_join_is_told_where_both_its_pictures_are(kind):
    clips = with_places(_shots(kind), 16 / 9, 30.0, lambda _clip: 9 / 16)

    first, second = clips[0].drawn_join.options["places"]
    assert (first.cut_seconds, second.cut_seconds) == (3.0, 1)
    # An upright video in a wide frame stands in its middle.
    assert second(0.0).width == pytest.approx((9 / 16) ** 2)


@pytest.mark.parametrize(
    ("kind", "changes", "aspect"),
    [
        (OPENING, {"is_photo": False}, 1.0),
        (OPENING, {"place": None}, 1.0),
        (OPENING, {}, None),
        (CROSSING, {"tail_reach": 0.2}, 1.0),
        (CROSSING, {"is_photo": True}, 1.0),
        (CROSSING, {"drawn_join": DrawnJoin(CROSSING, "b", {"track": [None]})}, 1.0),
    ],
    ids=["a video", "no place", "unknown next", "no picture past the cut", "a photo", "damaged"],
)
def test_a_join_whose_pictures_have_no_known_place_is_taken_off_and_says_so(
    kind, changes, aspect, caplog
):
    with caplog.at_level(logging.INFO):
        clips = with_places(_shots(kind, **changes), 16 / 9, 30.0, lambda _clip: aspect)

    assert clips[0].drawn_join is None
    assert len(caplog.records) == 1


def test_every_other_join_is_left_as_it_is():
    clips = _shots(WHIP)

    assert with_places(clips, 16 / 9, 30.0, lambda _clip: None) == clips


@pytest.mark.parametrize("transfer", ["pq", "hlg"])
@pytest.mark.parametrize(
    ("effect", "options", "turned"),
    [(OPENING, {"outline": BOX}, True), (CROSSING, {"track": POLE}, False)],
)
def test_the_opening_gets_an_hdr_films_pictures_in_ordinary_values(
    effect, options, turned, transfer
):
    """What crosses the lens has its own way with light, and would do it twice."""
    canvas = Canvas(*SIZE, 30.0, transfer=transfer)
    join = played_join(DrawnJoin(effect, "next", {"places": (FULL, FULL), **options}), canvas)

    assert join is not None and (join.space is not None) == turned


@pytest.mark.parametrize("semi_planar", [False, True], ids=["planar", "p010"])
@pytest.mark.parametrize("transfer", ["pq", "hlg"])
@pytest.mark.parametrize(
    "colour",
    [(1.35, 1.35, 1.35), (1.3, 1.1, 0.7), (0.9, 0.0, 0.0), (0.0, 0.8, 0.1)],
    ids=["lighter than white", "sand in the sun", "the film's own red", "its own green"],
)
def test_a_picture_keeps_its_light_and_colours_in_the_join_of_an_hdr_film(
    colour, transfer, semi_planar
):
    """Ordinary video has no room for these: neither above its white nor beside its colours."""
    frame = _filled(colour, transfer, semi_planar)
    canvas = Canvas(*SIZE, 30.0, semi_planar, transfer)
    options = {"places": (FULL, FULL), "outline": BOX, "seed": 3}
    join = played_join(DrawnJoin(OPENING, "next", options), canvas)
    assert join is not None

    for at in (-40, -24, -8, 20):
        drawn = join.draw(frame, frame, join.before + at, np.empty_like(frame))
        apart = drawn.astype(int) - frame.astype(int)
        assert np.abs(apart).max() <= (2 * 64 if semi_planar else 2), at
