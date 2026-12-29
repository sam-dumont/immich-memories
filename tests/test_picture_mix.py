"""Two pictures of an HDR film mix as they do in an ordinary one."""

from __future__ import annotations

import cv2
import numpy as np
import pytest

from immich_memories.processing import picture_mix
from immich_memories.processing.drawn_joins import (
    CARRY_ON,
    COLOUR,
    CROSSING,
    INSET,
    PUNCH,
    WHIP,
    DrawnJoin,
    played_join,
)
from immich_memories.processing.frame_planes import frame_planes
from immich_memories.processing.join_canvas import Canvas
from immich_memories.processing.join_carry_on import packed_outline
from immich_memories.processing.join_views import FittedPicture, ShotView
from immich_memories.processing.picture_mix import Ordinary, mix

_SIZE = (64, 48)
_DARK, _LIGHT = (34, 26, 40), (226, 220, 200)
_BLUE, _YELLOW = (30, 60, 160), (225, 185, 40)
_RED, _GREEN = (190, 35, 35), (60, 130, 45)
# BT.2087: the light of BT.709 colours as BT.2020 has it. BT.2100: the two curves.
_WIDE = np.array([[0.6274, 0.3293, 0.0433], [0.0691, 0.9195, 0.0114], [0.0164, 0.088, 0.8956]])
_LUMA = np.array([0.2627, 0.678, 0.0593])


def _codes(video: np.ndarray, transfer: str) -> np.ndarray:
    """Y, Cb and Cr of the 10-bit film for a colour in ordinary video's values, 1 being white."""
    nits = _WIDE @ (203 * np.sign(video) * np.abs(video) ** 2.4)
    nits = np.maximum(nits, 0)
    if transfer == "pq":
        power = (nits / 10_000) ** (2610 / 16384)
        r, g, b = ((3424 / 4096 + 2413 / 128 * power) / (1 + 2392 / 128 * power)) ** (2523 / 32)
    else:
        scene = (
            nits / 1000 * max(float(nits @ _LUMA), 1e-9) ** (1 / 1.2 - 1) / 1000 ** (1 / 1.2 - 1)
        )
        above = 0.17883277 * np.log(np.maximum(12 * scene - 0.28466892, 1e-9)) + 0.55991073
        r, g, b = np.where(scene <= 1 / 12, np.sqrt(3 * scene), above)
    y = 0.2627 * r + 0.678 * g + 0.0593 * b
    return np.array([64 + 876 * y, 512 + 896 * (b - y) / 1.8814, 512 + 896 * (r - y) / 1.4746])


def _frame(codes: np.ndarray, semi_planar: bool = False) -> np.ndarray:
    pixels, (y, cb, cr) = _SIZE[0] * _SIZE[1], np.rint(codes)
    chroma = np.concatenate([np.full(pixels // 4, cb), np.full(pixels // 4, cr)])
    if semi_planar:
        chroma = np.tile([cb, cr], pixels // 4)
    flat = np.concatenate([np.full(pixels, y), chroma]).astype(np.uint16)
    return flat << 6 if semi_planar else flat


def _colour(frame: np.ndarray, semi_planar: bool = False) -> np.ndarray:
    planes = frame_planes(frame, *_SIZE, semi_planar)
    if semi_planar:
        y, chroma = planes[0][20, 30], planes[1][10, 15]
        return np.array([y, *chroma]) / 64
    return np.array([plane[10, 15] for plane in planes], np.float64)


@pytest.mark.parametrize("semi_planar", [False, True], ids=["planar", "p010"])
@pytest.mark.parametrize("transfer", ["pq", "hlg"])
@pytest.mark.parametrize(
    ("before", "after"),
    [(_DARK, _LIGHT), (_LIGHT, _DARK), (_BLUE, _YELLOW), (_RED, _GREEN), (_RED, _BLUE)],
)
def test_the_middle_of_a_mix_is_the_colour_an_ordinary_film_has_there(
    before, after, transfer: str, semi_planar: bool
):
    canvas = Canvas(*_SIZE, 30.0, semi_planar, transfer)
    old, new = np.array(before) / 255, np.array(after) / 255
    out = np.zeros(_SIZE[0] * _SIZE[1] * 3 // 2, np.uint16)

    for share in (0.2, 0.5, 0.8):
        mix(*(_frame(_codes(one, transfer), semi_planar) for one in (old, new)), share, out, canvas)

        wanted = _codes(old * (1 - share) + new * share, transfer)
        assert np.abs(_colour(out, semi_planar) - wanted).max() <= 2, share


@pytest.mark.parametrize("transfer", ["pq", "hlg"])
def test_light_above_white_survives_a_mix(transfer: str):
    """The sun on snow at three times the light of white, half gone."""
    canvas = Canvas(*_SIZE, 30.0, False, transfer)
    sun, dark = np.array([1.58, 1.55, 1.45]), np.array(_DARK) / 255
    out = np.zeros(_SIZE[0] * _SIZE[1] * 3 // 2, np.uint16)

    mix(_frame(_codes(sun, transfer)), _frame(_codes(dark, transfer)), 0.2, out, canvas)

    wanted = _codes(sun * 0.8 + dark * 0.2, transfer)
    assert wanted[0] > _codes(np.ones(3), transfer)[0]
    assert np.abs(_colour(out) - wanted).max() <= 2


@pytest.mark.parametrize("transfer", ["pq", "hlg"])
def test_a_picture_that_is_all_there_keeps_every_value(transfer: str):
    canvas = Canvas(*_SIZE, 30.0, False, transfer)
    rng = np.random.default_rng(3)
    old, new = (rng.integers(64, 900, _SIZE[0] * _SIZE[1] * 3 // 2).astype(np.uint16) for _ in "ab")
    out = np.zeros_like(old)

    for share, whole in ((0.0, old), (1.0, new)):
        mix(old, new, share, out, canvas)
        np.testing.assert_array_equal(out, whole)


def test_an_ordinary_film_mixes_exactly_as_before():
    canvas = Canvas(*_SIZE, 30.0)
    rng = np.random.default_rng(4)
    old, new = (rng.integers(0, 256, _SIZE[0] * _SIZE[1] * 3 // 2).astype(np.uint8) for _ in "ab")
    out = np.zeros_like(old)

    mix(old, new, 0.4, out, canvas)

    np.testing.assert_array_equal(out, cv2.addWeighted(old, 0.6, new, 0.4, 0).reshape(-1))


@pytest.mark.parametrize("transfer", ["pq", "hlg"])
def test_a_real_looking_picture_comes_back_from_ordinary_values_as_it_was(transfer: str):
    """What a join only moves goes there and back."""
    canvas = Canvas(*_SIZE, 30.0, False, transfer)
    across, down = np.meshgrid(np.linspace(0, 1.3, _SIZE[0]), np.linspace(0.1, 1, _SIZE[1]))
    planes = [
        np.zeros((_SIZE[1], _SIZE[0])),
        *(np.zeros((_SIZE[1] // 2, _SIZE[0] // 2)) for _ in "uv"),
    ]
    for y in range(_SIZE[1]):
        for x in range(_SIZE[0]):
            colour = _codes(
                np.array([across[y, x], 0.8 * down[y, x], 0.5 * across[y, x]]), transfer
            )
            planes[0][y, x] = colour[0]
            if x % 2 == y % 2 == 0:
                planes[1][y // 2, x // 2], planes[2][y // 2, x // 2] = colour[1:]
    frame = np.rint(np.concatenate([plane.ravel() for plane in planes])).astype(np.uint16)

    back = np.zeros_like(frame)
    space = Ordinary(canvas)
    space.back(space.there(frame), back)

    off = np.abs(back.astype(int) - frame)
    assert np.percentile(off, 99) <= 2
    assert off.max() <= 6


_WALKER = {
    "boxes": [[at, 0.4, 0.4, 0.6, 0.8] for at in (-30, 60)],
    "outlines": [[at, packed_outline(np.ones((32, 32)))] for at in (-30, 60)],
}
_JOIN = {"seed": 5, "faces": [], "picture": 16 / 9, "following": 16 / 9, "fps": 30}
_JOIN |= {
    "track": [(-20, (1.1, 1.0), (1.2, 1.1)), (20, (-0.1, -0.2), (0.0, -0.1))],
    "places": (ShotView(FittedPicture(1.0, 1.0), 0.0),) * 2,
    "before": _WALKER,
    "after": _WALKER,
    "zooms": (1.2, 1.1),
    "spot": (0.5, 0.6),
}


def _bars(one: tuple[int, int, int], other: tuple[int, int, int], size: tuple[int, int], transfer):
    """A picture of two colours side by side, as a frame of an ordinary film or of an HDR one."""
    width, height = size
    colours = []
    for rgb in (one, other):
        video = np.array(rgb) / 255
        if transfer:
            colours.append(np.rint(_codes(video, transfer)))
            continue
        y = video @ (0.2126, 0.7152, 0.0722)
        blue, red = (video[2] - y) / 1.8556, (video[0] - y) / 1.5748
        colours.append(np.rint([16 + 219 * y, 128 + 224 * blue, 128 + 224 * red]))
    planes = []
    for n, shrink in enumerate((1, 2, 2)):
        plane = np.full((height // shrink, width // shrink), colours[0][n])
        plane[:, width // shrink // 2 :] = colours[1][n]
        planes.append(plane.ravel())
    return np.concatenate(planes).astype(np.uint16 if transfer else np.uint8)


def _as_the_film_has_it(frame: np.ndarray, size: tuple[int, int], transfer: str) -> np.ndarray:
    """An ordinary film's drawn frame in the values this HDR film should have there."""
    y, cb, cr = (plane.astype(float) for plane in frame_planes(frame, *size))
    y, blue, red = (y[::2, ::2] - 16) / 219, (cb - 128) / 224, (cr - 128) / 224
    r, b = y + 1.5748 * red, y + 1.8556 * blue
    rgb = np.stack([r, (y - 0.2126 * r - 0.0722 * b) / 0.7152, b], -1)
    return np.array([[_codes(colour, transfer) for colour in row] for row in rgb])


@pytest.mark.parametrize("transfer", ["pq", "hlg"])
@pytest.mark.parametrize(
    ("effect", "index"),
    [
        (WHIP, 5),
        (WHIP, 7),
        (PUNCH, 4),
        (COLOUR, 16),
        (INSET, 20),
        (INSET, 38),
        (CROSSING, 24),
        (CARRY_ON, 20),
        (CARRY_ON, 32),
    ],
)
def test_a_join_in_an_hdr_film_looks_as_in_an_ordinary_one(effect, index, transfer: str):
    size = (320, 180)
    shots = ((_DARK, _BLUE), (_LIGHT, _YELLOW))
    films = {}
    for kind in (None, transfer):
        join = played_join(DrawnJoin(effect, "next", _JOIN), Canvas(*size, 30.0, False, kind))
        frames = [_bars(*colours, size, kind) for colours in shots]
        films[kind] = join.draw(*frames, index, np.empty_like(frames[0]))

    wanted = _as_the_film_has_it(films[None], size, transfer)
    planes = frame_planes(films[transfer], *size)
    seen = np.stack([planes[0][::2, ::2], *planes[1:]], -1)

    # An ordinary film has eight bits, and one of its steps is up to six of these.
    assert np.percentile(np.abs(seen - wanted), 98) <= 8


@pytest.mark.parametrize("transfer", ["pq", "hlg"])
def test_what_a_join_does_not_touch_keeps_every_value(transfer: str):
    size = (640, 360)
    join = played_join(DrawnJoin(COLOUR, "next", _JOIN), Canvas(*size, 30.0, False, transfer))
    rng = np.random.default_rng(6)
    before, after = (
        rng.integers(300, 600, size[0] * size[1] * 3 // 2).astype(np.uint16) for _ in "ab"
    )
    first = next(
        out
        for index in range(20)
        if (out := join.draw(before, after, index, np.empty_like(before))) is not before
    )

    same = frame_planes(first, *size)[0] == frame_planes(before, *size)[0]
    rows, columns = np.flatnonzero(~same.all(axis=1)), np.flatnonzero(~same.all(axis=0))
    assert len(rows) and len(rows) < size[1] * 0.8
    assert len(columns) < size[0] * 0.8


@pytest.mark.parametrize("semi_planar", [False, True], ids=["planar", "p010"])
def test_a_picture_worked_on_in_strips_is_the_same_as_in_one_piece(semi_planar, monkeypatch):
    canvas = Canvas(64, 96, 30.0, semi_planar, "hlg")
    values = np.random.default_rng(1).integers(64, 900, (2, 64 * 96 * 3 // 2), np.uint16)
    before, after = values << 6 if semi_planar else values
    made = []
    for rows in (96, 5):
        monkeypatch.setattr(picture_mix, "_STRIP", rows)
        made.append(np.empty_like(before))
        mix(before, after, 0.4, made[-1], canvas)
    np.testing.assert_array_equal(*made)
