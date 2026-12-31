"""The film's own joins, frame by frame: each stands on a straight cut, on every layout."""

from __future__ import annotations

import random
from itertools import pairwise

import cv2
import numpy as np
import pytest

from immich_memories.processing import drawn_joins
from immich_memories.processing.drawn_joins import (
    CARRY_ON,
    COLOUR,
    CROSSING,
    DRAWN_JOINS,
    INSET,
    LANDING,
    OPENING,
    PUNCH,
    TAKE_OFF,
    WHIP,
    DrawnJoin,
    join_frames_around,
    played_join,
)
from immich_memories.processing.film_light import as_film, as_video
from immich_memories.processing.join_canvas import Canvas, in_planes
from immich_memories.processing.join_carry_on import packed_outline
from immich_memories.processing.join_geometry import (
    CARD_WIDTH,
    card_spot,
    dive_centre,
    leaning_card,
    on_the_frame,
    opening_spot,
)
from immich_memories.processing.join_views import FittedPicture, ShotView
from immich_memories.processing.streaming_frame_blender import FrameBlender

SHAPES = {"landscape": (320, 180), "portrait": (180, 320), "square": (240, 240)}
_WALKER = {
    "boxes": [[at, 0.4, 0.4, 0.6, 0.8] for at in (-30, 60)],
    "outlines": [[at, packed_outline(np.ones((32, 32)))] for at in (-30, 60)],
}
OPTIONS = {"seed": 7, "side": 1, "lean": 0.3, "faces": [], "picture": 16 / 9, "following": 16 / 9}
# What the joins that need two particular shots know: a shape in the middle, a horizon in it, and a
# pole that passes from right to left. Both pictures fill the frame.
OPTIONS |= {
    "outline": [(0.3, 0.25), (0.7, 0.25), (0.7, 0.75), (0.3, 0.75)],
    "horizon": (0.5, 0.5),
    "next_horizon": (0.4, 0.4),
    "track": [(-20, (1.1, 1.0), (1.2, 1.1)), (20, (-0.1, -0.2), (0.0, -0.1))],
    "places": (ShotView(FittedPicture(1.0, 1.0), 0.0),) * 2,
    "before": _WALKER,
    "after": _WALKER,
    "zooms": (1.2, 1.1),
    "spot": (0.5, 0.6),
}
FACE = (0.42, 0.2, 0.58, 0.4)


def _frame(size, layout, light, seed=0):
    """A soft picture with something to see everywhere, as one of the film's frame layouts."""
    width, height = size
    down, across = np.mgrid[0:height, 0:width].astype(np.float32)
    luma = light + 0.1 * np.sin(across / 9 + seed) * np.cos(down / 11 + seed)
    chroma = [np.full((height // 2, width // 2), value, np.float32) for value in (0.45, 0.6)]
    if layout == "rgb":
        return np.repeat((luma * 255).astype(np.uint8)[..., None], 3, axis=2)
    flat = [luma, np.stack(chroma, axis=2)] if layout == "p010" else [luma, *chroma]
    top = {"yuv420p": 255, "yuv420p10": 1023, "p010": 1023}[layout]
    kind = np.uint8 if layout == "yuv420p" else np.uint16
    shift = 64 if layout == "p010" else 1
    return np.concatenate([(plane.ravel() * top).astype(kind) * shift for plane in flat])


def _drawn(effect, size=(320, 180), layout="yuv420p", fps=30, **options):
    before, after = _frame(size, layout, 0.3), _frame(size, layout, 0.6, seed=2)
    transfer = None if layout in {"yuv420p", "rgb"} else "hlg"
    canvas = Canvas(*size, fps, layout == "p010", transfer)
    join = played_join(DrawnJoin(effect, "next", OPTIONS | {"fps": fps} | options), canvas)
    assert join is not None
    out = np.empty_like(before)
    count = join.before + join.after
    return before, after, join, [join.draw(before, after, n, out).copy() for n in range(count)]


def _off(one, other):
    return float(np.abs(one.astype(float) - other).mean())


@pytest.mark.parametrize("effect", sorted(DRAWN_JOINS))
@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("layout", ["yuv420p", "yuv420p10", "p010", "rgb"])
def test_a_join_goes_from_one_shot_to_the_next(effect, shape, layout):
    before, after, _, frames = _drawn(effect, SHAPES[shape], layout)

    apart = _off(before, after)
    assert _off(frames[0], before) < 0.05 * apart
    assert _off(frames[-1], after) < 0.05 * apart
    # Neither shot stands in for the middle: the join is there.
    assert any(min(_off(f, before), _off(f, after)) > 0.05 * apart for f in frames)


@pytest.mark.parametrize("effect", [WHIP, PUNCH])
@pytest.mark.parametrize("fps", [30, 60])
def test_a_turn_is_on_the_cut_itself(effect, fps):
    before, after, join, frames = _drawn(effect, fps=fps)

    nearer = [_off(f, after) < _off(f, before) for f in frames]
    assert abs(nearer.index(True) - join.before) <= 1


def test_how_long_each_join_lasts():
    assert {kind: join_frames_around(kind, 30) for kind in DRAWN_JOINS - {CARRY_ON}} == {
        WHIP: (6, 7),
        PUNCH: (7, 10),
        COLOUR: (8, 28),
        INSET: (45, 0),
        OPENING: (44, 32),
        CROSSING: (24, 24),
    }
    assert join_frames_around(INSET, 60) == (90, 0)


@pytest.mark.parametrize("effect", [COLOUR, INSET, OPENING])
def test_a_seed_gives_the_same_frames_and_another_one_its_own(effect):
    first, again, other = (_drawn(effect, seed=seed)[-1] for seed in (7, 7, 8))

    assert np.array_equal(first, again)
    assert max(_off(a, b) for a, b in zip(first, other, strict=True)) > 0.5


def test_a_swing_goes_to_the_side_it_is_given():
    left, right = (_drawn(WHIP, side=side) for side in (-1, 1))

    before, after, join, _ = right
    middle = join.before + 1
    assert _off(left[-1][middle], right[-1][middle]) > 3


@pytest.mark.parametrize(
    ("effect", "options"), [(PUNCH, {"centre": (0.4, 0.6), "turn": 3.0}), (WHIP, {"slant": 6.0})]
)
def test_a_dive_and_a_swing_can_vary_and_still_end_on_the_shot(effect, options):
    _, after, join, varied = _drawn(effect, **options)
    plain = _drawn(effect)[-1]

    assert _off(varied[join.before], plain[join.before]) > 1
    assert _off(varied[-1], after) < 0.05 * _off(after, _drawn(effect)[0])


def test_a_small_picture_leaves_the_faces_alone_until_it_grows():
    size = SHAPES["landscape"]
    flat = np.full(320 * 180 * 3 // 2, 100, np.uint8)
    canvas = Canvas(*size, 30)
    join = played_join(DrawnJoin(INSET, "next", OPTIONS | {"faces": [FACE]}), canvas)

    left, top, right, bottom = (
        round(share * edge) for share, edge in zip(FACE, (*size, *size), strict=True)
    )
    out = np.empty_like(flat)
    for n in range(24):
        shown = join.draw(flat, np.full_like(flat, 220), n, out)[: 320 * 180].reshape(180, 320)
        # The picture behind goes a little darker; the shadow aside, nothing covers the face.
        assert shown[top:bottom, left:right].max() <= 100


def test_the_colour_shape_wears_the_next_pictures_own_colours():
    size = SHAPES["landscape"]
    grey = np.concatenate([np.full(320 * 180, 60, np.uint8), np.full(160 * 90 * 2, 128, np.uint8)])
    blue = np.concatenate(
        [np.full(320 * 180, 90, np.uint8), np.full(160 * 90, 200), np.full(160 * 90, 100)]
    ).astype(np.uint8)
    join = played_join(DrawnJoin(COLOUR, "next", OPTIONS), Canvas(*size, 30))

    frame = join.draw(grey, blue, join.before + 6, np.empty_like(grey))

    luma = frame[: 320 * 180]
    # A lighter wash of the blue stands around the shape: neither picture is that bright.
    assert (luma > 110).mean() > 0.02
    assert frame[320 * 180 : 320 * 180 + 160 * 90].max() > 128


# --- where a join opens ----------------------------------------------------------------------


@pytest.mark.parametrize("frame", [(1920.0, 1080.0), (1080.0, 1920.0), (1080.0, 1080.0)])
def test_a_spot_is_the_seeds_and_covers_no_face(frame):
    faces = [FACE]

    for seed in range(12):
        x, y = card_spot(faces, 16 / 9, frame, seed)
        assert (x, y) == card_spot(faces, 16 / 9, frame, seed)
        half = CARD_WIDTH * frame[0] / 2, CARD_WIDTH * frame[1] / 2
        left, top, right, bottom = on_the_frame(FACE, 16 / 9, frame[0] / frame[1])
        across = min(x + half[0], right * frame[0]) - max(x - half[0], left * frame[0])
        down = min(y + half[1], bottom * frame[1]) - max(y - half[1], top * frame[1])
        assert max(0, across) * max(0, down) < 0.02 * frame[0] * frame[1]
    assert len({card_spot(faces, 16 / 9, frame, seed) for seed in range(12)}) > 6


@pytest.mark.parametrize("frame", [(1920.0, 1080.0), (1080.0, 1920.0), (1080.0, 1080.0)])
def test_the_small_picture_leans_as_far_as_it_stays_on_the_frame_and_off_the_faces(frame):
    size = CARD_WIDTH * frame[0], CARD_WIDTH * frame[1]
    found = set()
    for seed in range(12):
        at = card_spot([FACE], 16 / 9, frame, seed)
        for lean in (-1.0, 0.0, 1.0):
            tilt, centre = leaning_card([FACE], 16 / 9, frame, at, lean)
            corners = cv2.boxPoints((centre, size, tilt))
            assert corners.min() > -0.01 and (corners.max(axis=0) < np.array(frame) + 0.01).all()
            assert tilt * lean >= 0
            found.add(tilt)
    assert min(found) < -10 and max(found) > 10
    assert min(map(abs, found)) <= 2


def test_a_shape_opens_on_the_side_it_is_given():
    frame = (1920.0, 1080.0)

    assert all(opening_spot([], 16 / 9, frame, seed, 1, 16 / 9)[0] > 960 for seed in range(8))
    assert all(opening_spot([], 16 / 9, frame, seed, -1, 16 / 9)[0] < 960 for seed in range(8))


@pytest.mark.parametrize(
    ("frame", "before", "after"),
    [
        ((1080.0, 1920.0), 16 / 9, 3 / 4),
        ((1080.0, 1920.0), 3 / 4, 16 / 9),
        ((1920.0, 1080.0), 9 / 16, 4 / 3),
        ((1080.0, 1080.0), 9 / 16, 16 / 9),
    ],
)
def test_a_shape_opens_on_both_pictures_never_on_the_blur_beside_them(frame, before, after):
    wide, high = frame
    for seed in range(12):
        x, y = opening_spot([], before, frame, seed, 1 if seed % 2 else -1, after)
        for shape in (before, after):
            across, down = min(wide, high * shape), min(high, wide / shape)
            assert abs(x - wide / 2) < across / 2 - 40 and abs(y - high / 2) < down / 2 - 40


@pytest.mark.parametrize("face", [(0.0, 0.0, 1.0, 1.0), (0.1, 0.05, 0.9, 0.95)])
def test_a_shape_has_no_spot_on_a_picture_that_is_all_face(face):
    for seed in range(12):
        for frame in ((1080.0, 1920.0), (1920.0, 1080.0), (1080.0, 1080.0)):
            assert opening_spot([face], 3 / 4, frame, seed, 1, 3 / 4) is None


def test_a_shape_opens_beside_a_large_face_or_not_at_all():
    face = (0.15, 0.1, 0.85, 0.85)
    left, top, right, bottom = on_the_frame(face, 3 / 4, 1080 / 1920)
    spots = [opening_spot([face], 3 / 4, (1080.0, 1920.0), seed, 1, 3 / 4) for seed in range(12)]
    for x, y in filter(None, spots):
        assert not (left < x / 1080 < right and top < y / 1920 < bottom)


@pytest.mark.parametrize("effect", [COLOUR, INSET])
def test_a_join_without_a_free_spot_is_a_plain_cut_and_the_log_says_so(effect, caplog):
    options = OPTIONS | {"faces": [(0.0, 0.0, 1.0, 1.0)]}
    assert played_join(DrawnJoin(effect, "next", options), Canvas(320, 180, 30)) is None
    assert [record.levelname for record in caplog.records] == ["WARNING"]


def test_a_join_that_breaks_while_getting_ready_is_a_plain_cut(monkeypatch, caplog):
    def broken(*_asked):
        raise IndexError("nothing to choose from")

    monkeypatch.setitem(drawn_joins._DRAWINGS, COLOUR, broken)
    assert played_join(DrawnJoin(COLOUR, "next", OPTIONS), Canvas(320, 180, 30)) is None
    assert [record.levelname for record in caplog.records] == ["WARNING"]


def test_a_shape_still_opens_somewhere_beside_a_very_long_picture():
    assert opening_spot([], 8.0, (1080.0, 1920.0), 3, 1, 0.1) == (540.0, 960.0)


def test_no_small_picture_when_faces_are_all_over():
    everywhere = [(x, y, x + 0.2, y + 0.2) for x in (0.05, 0.75) for y in (0.05, 0.75)]
    options = OPTIONS | {"faces": everywhere, "picture": 1.5}

    assert card_spot(everywhere, 1.5, (1920.0, 1080.0), 1) is None
    assert played_join(DrawnJoin(INSET, "next", options), Canvas(320, 180, 30)) is None


def test_a_face_may_be_wherever_the_film_frames_its_picture():
    left, top, right, bottom = on_the_frame((0.4, 0.1, 0.6, 0.3), 9 / 16, 16 / 9)

    # Whole, the upright picture is a narrow strip; cropped, the face is far above the frame.
    assert left < 0.4 and right > 0.6
    assert top < 0 and bottom > 0.3


# --- when one can't be drawn -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("effect", "options"),
    [
        ("later", OPTIONS),
        (INSET, {}),
        (INSET, OPTIONS | {"faces": [["left", 0, 1, 1]]}),
        (COLOUR, OPTIONS | {"picture": "wide"}),
        (COLOUR, OPTIONS | {"seed": None}),
        (WHIP, OPTIONS | {"side": "left"}),
    ],
    ids=["of a later version", "nothing known", "a bad face", "a bad shape", "no seed", "no side"],
)
def test_a_join_that_cannot_be_read_leaves_the_cut_plain(effect, options):
    assert played_join(DrawnJoin(effect, "next", options), Canvas(320, 180, 30)) is None


class _Sink:
    def __init__(self):
        self.frames = []

    def write_frame(self, frame):
        self.frames.append(frame.copy())


def test_a_join_that_breaks_while_it_is_drawn_ends_as_a_straight_cut(caplog, monkeypatch):
    before, after, join, _ = _drawn(WHIP)
    monkeypatch.setattr(
        type(join.drawing), "draw", lambda *_: (_ for _ in ()).throw(ValueError("no"))
    )
    sink = _Sink()

    count = join.before + join.after
    FrameBlender(sink, 320, 180, planar_sdr=True).emit_join(
        iter([before] * count), iter([after] * count), join
    )

    assert len(sink.frames) == count
    assert all(np.array_equal(f, before) for f in sink.frames[: join.before])
    assert all(np.array_equal(f, after) for f in sink.frames[join.before :])
    assert caplog.text.count("they cut instead") == 1


def test_a_dive_leaves_the_middle_but_no_face():
    beside, corner = (0.4, 0.4, 0.6, 0.6), (0.7, 0.1, 0.9, 0.3)
    shot = 16 / 9
    rngs = [random.Random(seed) for seed in range(30)]

    free = {dive_centre(rng, [((), shot), ((), shot)], shot) for rng in rngs}
    kept = [dive_centre(rng, [((corner,), shot), ((beside,), shot)], shot) for rng in rngs]

    assert len(free) > 20
    # A face up on the right: the dive never goes the other way.
    assert not any(x < 0.5 and y > 0.5 for x, y in kept)
    assert any((x, y) != (0.5, 0.5) for x, y in kept)
    assert dive_centre(rngs[0], [(None, shot), ((), shot)], shot) == (0.5, 0.5)


# --- to a route map and back ------------------------------------------------------------------


def _spots(count, at=(0.7, 0.3)):
    return {"spots": [at] * count, "tilt": 4.0}


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("layout", ["yuv420p", "yuv420p10", "p010", "rgb"])
def test_a_shot_lands_at_its_place_on_the_map_and_is_gone_in_the_end(shape, layout):
    before, after, join, frames = _drawn(LANDING, SHAPES[shape], layout, **_spots(61))
    apart = _off(before, after)

    assert join.before == 0
    # Full screen at first, and no jump there.
    assert _off(frames[0], before) < 0.05 * apart
    assert _off(frames[2], before) < 0.2 * apart
    assert _off(frames[-1], after) < 0.05 * apart
    small = [_off(frame, after) for frame in frames]
    assert small[24] < 0.4 * small[4]


def test_a_landed_shot_stands_where_it_was_taken():
    _, after, _, frames = _drawn(LANDING, (320, 180), "rgb", **_spots(61))
    down, across = np.nonzero(np.abs(frames[30].astype(int) - after).max(axis=2) > 20)

    assert (across.mean() / 320, down.mean() / 180) == pytest.approx((0.7, 0.3), abs=0.05)


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("layout", ["yuv420p", "yuv420p10", "p010", "rgb"])
def test_a_shot_opens_from_its_place_and_is_whole_on_the_cut(shape, layout):
    before, after, join, frames = _drawn(TAKE_OFF, SHAPES[shape], layout, **_spots(23))
    apart = _off(before, after)

    assert _off(frames[0], before) < 0.05 * apart
    # Nothing of the map is left on the shot: from the cut on, it is the film's own frame.
    assert join.after == 0
    np.testing.assert_array_equal(join.draw(before, after, join.before, frames[0].copy()), after)
    grown = [_off(frame, before) for frame in frames]
    assert all(two > one - 0.02 * apart for one, two in pairwise(grown))


@pytest.mark.parametrize("transfer", ["pq", "hlg"])
@pytest.mark.parametrize(("effect", "at"), [(LANDING, 14), (LANDING, 30), (TAKE_OFF, 30)])
def test_a_flight_has_the_shadow_and_the_rim_of_a_standard_film_in_hdr(effect, at, transfer):
    """The same two pictures in both kinds of film, and what a screen shows of the drawing."""

    def shown(kind):
        canvas = Canvas(640, 360, 30, False, kind)

        def flat(grey):
            codes = in_planes(as_film(np.full(3, grey), kind), np.empty(0, np.uint16), canvas)
            sizes = (640 * 360, 320 * 180, 320 * 180)
            return np.concatenate(
                [np.full(size, code) for size, code in zip(sizes, codes, strict=True)]
            ).astype(np.uint16)

        shot, ground = flat(0.3), flat(0.85)
        join = played_join(DrawnJoin(effect, "next", _spots(61) | {"fps": 30}), canvas)
        pair = (shot, ground) if effect == LANDING else (ground, shot)
        out = join.draw(*pair, at, np.empty_like(shot))
        luma = (out[: 640 * 360].astype(np.float32) - 64) / 876
        return as_video(np.repeat(luma[:, None], 3, axis=1), kind)[:, 0]

    ordinary, ours = shown(None), shown(transfer)
    rim = ordinary > 0.92
    assert rim.any() and ((ordinary > 0.45) & (ordinary < 0.75)).any()
    assert np.median(np.abs(ours[rim] - ordinary[rim])) < 0.02
    # Soft edges mix the values themselves, and a shadow in HLG is only about as dark.
    apart = float(np.percentile(np.abs(ours - ordinary), 97))
    assert apart < 0.06


def test_a_shot_goes_on_moving_while_it_lands_and_opens():
    """Both are drawn from the film's own frames: another one gives another drawing."""
    for effect, at in ((LANDING, 12), (TAKE_OFF, 38)):
        canvas = Canvas(320, 180, 30, False, None)
        join = played_join(DrawnJoin(effect, "next", _spots(61) | {"fps": 30}), canvas)
        out = np.empty((180, 320, 3), np.uint8)
        ground = _frame((320, 180), "rgb", 0.3)
        shots = [_frame((320, 180), "rgb", 0.6, seed) for seed in (1, 2)]
        pairs = [(shot, ground) if effect == LANDING else (ground, shot) for shot in shots]
        one, two = (join.draw(*pair, at, out).copy() for pair in pairs)
        assert _off(one, two) > 0.15 * _off(*shots)
