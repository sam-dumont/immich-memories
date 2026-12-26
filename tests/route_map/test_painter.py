"""What is on the frames: the route so far, a picture beside its place, and the whole at the end."""

from __future__ import annotations

import cv2
import numpy as np
import pytest

from immich_memories.route_map import render as render_module
from immich_memories.route_map.render import frames_at_once, paint
from immich_memories.route_map.scene import Look, Words
from tests.route_map.scenes import PICTURE, ROUTE, scene, winding

SHAPES = {"tall": (270, 480), "square": (360, 360), "wide": (480, 270)}
FPS = 10


@pytest.fixture(params=SHAPES.values(), ids=SHAPES)
def shape(request) -> tuple[int, int]:
    return request.param


@pytest.fixture(params=[Look.PAPER, Look.PROFILE, Look.MAP, Look.FOLLOW])
def look(request, monkeypatch) -> Look:
    # WHY: the satellite pictures come from the network.
    monkeypatch.setattr(render_module, "Satellite", Fields)
    return request.param


class Fields:
    """Green ground instead of satellite pictures."""

    pale = False
    credit = "Imagery"

    def __init__(self, plane) -> None: ...

    def reaches(self, cameras, width) -> bool:
        return True

    def seen(self, camera, width):
        return np.full((len(camera.scales), width, 3), (70, 95, 60), np.uint8)


def like(frame: np.ndarray, colour: tuple[int, int, int], within: int = 40) -> np.ndarray:
    return np.abs(frame.astype(int) - colour).max(axis=2) <= within


def at(painter, seconds: float) -> np.ndarray:
    return painter.frame(min(len(painter) - 1, round(seconds * FPS)))


def test_a_picture_stands_still_beside_its_place(look, shape):
    painter = paint(scene(look), *shape, FPS)

    first, later = at(painter, 2.2), at(painter, 4.0)

    assert np.array_equal(first, later)
    share = like(first, PICTURE).mean()
    assert share > 0.1


def test_the_route_grows_and_ends_whole_with_every_picture_on_it(look, shape):
    painter = paint(scene(look), *shape, FPS)

    start, end = painter.frame(0), painter.frame(len(painter) - 1)

    assert like(start, ROUTE).sum() < like(end, ROUTE).sum()
    assert 0.002 < like(end, PICTURE).mean() < 0.2
    assert np.array_equal(end, painter.frame(len(painter) - 4))


def test_a_frame_that_repeats_the_one_before_is_not_drawn_again(look, shape):
    painter = paint(scene(look), *shape, FPS)
    frames = [painter.frame(number) for number in range(len(painter))]
    repeats = [number for number in range(len(painter)) if painter.repeats(number)]

    assert all(np.array_equal(frames[number], frames[number - 1]) for number in repeats)
    # A picture stands still for most of the time, and so does the work.
    assert len(repeats) > 0.4 * len(painter)
    assert not painter.repeats(0)


def test_nothing_flashes_and_no_frame_is_black(look, shape):
    painter = paint(scene(look), *shape, 30)

    light = np.array([painter.frame(n).mean() for n in range(len(painter))])

    assert np.abs(np.diff(light)).max() < 30
    assert light.min() > 40


def test_a_frame_doesnt_depend_on_the_ones_before(look):
    one, other = (paint(scene(look), 270, 480, FPS) for _ in range(2))

    for number in range(40):
        one.frame(number)

    assert np.array_equal(one.frame(41), other.frame(41))


def test_a_hole_in_the_recording_stays_empty():
    """Two pieces, five kilometres apart: between them there is no line on the closing view."""
    pieces = [winding(4), winding(4, start_km=9)]
    painter = paint(scene(lines=pieces, shares=(0.2,)), 270, 480, FPS)
    end = painter.frame(len(painter) - 1)
    camera = painter.journey.camera(len(painter) - 1)
    hole = [
        piece[i] for piece, i in zip(painter.scene.course.between(0, 1e9), (-1, 0), strict=True)
    ]
    (across, down), _ = (value.mean(axis=0) for value in camera.project(*np.array(hole).T))

    near = end[int(down) - 12 : int(down) + 12]

    assert abs(across - 135) < 135
    assert not like(near, ROUTE).any()


def test_the_other_days_of_a_journey_are_there_and_the_last_view_holds_them_all():
    yesterday = (230, 120, 40)
    words = Words("Day 2", "12.0 km", closing=("2 days", "24.0 km"))
    others = [([winding(12, start_km=12)], yesterday, True)]

    whole = paint(scene(words=words, others=others, whole=True), 270, 480, FPS)
    alone = paint(scene(words=words), 270, 480, FPS)

    assert like(whole.frame(len(whole) - 1), yesterday).sum() > 50
    assert not like(alone.frame(len(alone) - 1), yesterday).any()


def test_without_satellite_pictures_the_route_is_drawn_on_paper(monkeypatch):
    class Unreachable:
        pale, credit = False, ""

        def __init__(self, plane) -> None: ...

        def reaches(self, cameras, width) -> bool:
            return False

    # WHY: the satellite pictures come from the network, which is down here.
    monkeypatch.setattr(render_module, "Satellite", Unreachable)

    painter = paint(scene(Look.FOLLOW), 270, 480, FPS)

    assert painter.ground.pale
    assert painter.scene.look is Look.PAPER


@pytest.mark.feature("tracks.route-map")
@pytest.mark.parametrize("asked", list(Look))
def test_no_satellite_picture_is_asked_for_when_the_owner_did_not_allow_it(monkeypatch, asked):
    def asks(plane):
        raise AssertionError("asked for satellite pictures")

    # WHY: asking is what must not happen.
    monkeypatch.setattr(render_module, "Satellite", asks)

    painter = paint(scene(asked), 270, 480, FPS, tiles=False)

    assert painter.ground.pale
    assert painter.scene.look is (Look.PROFILE if asked is Look.PROFILE else Look.PAPER)
    assert like(at(painter, 3), PICTURE).any()


def test_a_frame_for_hdr_keeps_its_white_below_the_sdr_ceiling():
    bright, held = (paint(scene(), 270, 480, FPS, hdr=hdr) for hdr in (False, True))

    assert at(held, 2.5).max() < at(bright, 2.5).max()


def test_pictures_out_of_order_or_without_a_moment_are_refused():
    with pytest.raises(ValueError, match="route's order"):
        scene(shares=(0.6, 0.3))


def test_a_small_container_draws_one_4k_frame_at_a_time():
    gigabyte, full_hd, four_k = 2**30, 1920 * 1080, 3840 * 2160
    assert frames_at_once(four_k, 4 * gigabyte, 8) == 1
    assert frames_at_once(full_hd, 4 * gigabyte, 8) == 4
    assert frames_at_once(four_k, 32 * gigabyte, 2) == 2
    assert frames_at_once(full_hd, None, 8) == 1


def test_a_small_picture_is_whole_or_gone_beside_a_large_one(look, shape):
    painter = paint(scene(look, shares=(0.3, 0.32, 0.34)), *shape, FPS)
    # The third large picture stands still here, over or beside the two small ones.
    still = at(painter, 9.5)

    shown = like(still, PICTURE)
    parts, _, boxes, _ = cv2.connectedComponentsWithStats(shown.astype(np.uint8))
    sizes = sorted(box[4] for box in boxes[1:parts] if box[4] > 8)
    small = [size for size in sizes if size < 0.5 * sizes[-1]]
    assert all(size > 0.6 * max(small) for size in small)
