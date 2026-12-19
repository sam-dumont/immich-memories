"""What a shared slot shows behind its cells, and how it moves (#2468)."""

import numpy as np
import pytest

from immich_memories.processing import slot_timing
from immich_memories.processing.shot_layout import CellBox, SharedSlot, cell_boxes
from immich_memories.processing.slot_motion import (
    CellPose,
    cell_pose,
    cell_shift,
    frame_view,
    paint_cell,
    viewed,
    wash,
)
from immich_memories.processing.slot_timing import (
    ENTRANCES,
    SlotTiming,
    slot_entrances,
    slot_extensions,
)


def _timing(budget=4.0, opening=0.5, closing=0.5, entrance="slide"):
    return SlotTiming.around(budget, opening, closing, entrance)


@pytest.mark.parametrize("entrance", ["none", "grow", "slide"])
@pytest.mark.parametrize("count", [2, 3])
def test_every_cell_moves_on_the_same_frames(entrance, count):
    """One progress for the whole slot: no cell starts, lands or leaves before another."""
    timing = _timing(opening=0.5, closing=1.0, entrance=entrance)

    for frame in range(round(timing.seconds * 30) + 1):
        poses = [cell_pose(i, frame / 30, timing) for i in range(count)]
        amounts = {(p.scale, p.opacity, max(abs(p.away[0]), abs(p.away[1]))) for p in poses}
        assert len(amounts) == 1, (frame, poses)


def test_the_way_in_is_slow_under_the_join_and_speeds_up_once_it_is_over():
    timing = _timing(opening=0.5, closing=0.0)
    way = timing.way_in

    def speed(t):
        return (timing.progress(t + 0.001) - timing.progress(t - 0.001)) / 0.002

    # Under the join only a small part of the way, starting from a standstill.
    assert timing.progress(0.0) == 0.0 and speed(0.001) < 0.01
    assert timing.progress(0.5) == pytest.approx(way.share) and way.share < 0.3
    # Fastest just past the join, at the same speed on both sides of it, then a soft landing.
    assert speed(0.499) == pytest.approx(speed(0.501), rel=0.02)
    assert speed(0.5) > speed(0.3) > speed(0.1)
    assert speed(0.55) > speed(0.8) > speed(1.05)
    assert timing.progress(1.1) == 1.0 and speed(1.0995) < 0.05


def test_the_way_out_is_the_way_in_reversed():
    timing = _timing(opening=0.5, closing=0.5)

    for step in range(12):
        t = step / 10
        assert timing.progress(timing.seconds - t) == pytest.approx(timing.progress(t))


def test_two_slots_back_to_back_move_slowly_through_the_join_between_them():
    first, second = _timing(closing=0.5), _timing(opening=0.5)

    # Through the shared 0.5 s join, each is within its slow part of the way.
    for step in range(6):
        t = step / 10
        assert first.progress(first.seconds - 0.5 + t) <= first.way_out.share + 1e-9
        assert second.progress(t) <= second.way_in.share + 1e-9


def test_each_slot_gets_its_own_entrance_the_same_on_every_render(monkeypatch):
    monkeypatch.setattr(slot_timing, "SLOT_ENTRANCE", None)
    slots = [SharedSlot((f"a{n}", f"b{n}"), 3.0) for n in range(12)]

    picked = slot_entrances(slots)

    assert picked == slot_entrances(list(slots))
    assert set(picked) == set(ENTRANCES)
    assert all(a != b for a, b in zip(picked, picked[1:], strict=False))
    assert slot_entrances(slots[:1]) != () and len(slot_entrances(slots[:1])) == 1


def test_a_pinned_entrance_holds_for_every_slot(monkeypatch):
    monkeypatch.setattr(slot_timing, "SLOT_ENTRANCE", "grow")
    slots = [SharedSlot(("a", "b"), 3.0), SharedSlot(("c", "d"), 3.0)]

    assert slot_entrances(slots) == ("grow", "grow")
    assert slot_extensions(slots, 0.5) == {slot: pytest.approx(1.7) for slot in slots}


@pytest.mark.parametrize("entrance", ["none", "grow", "slide"])
@pytest.mark.parametrize(("opening", "closing"), [(0.0, 0.0), (0.5, 0.5), (1.0, 0.5), (0.25, 1.0)])
def test_the_cells_hold_for_the_budget_less_half_a_second_at_most(entrance, opening, closing):
    timing = _timing(4.0, opening, closing, entrance)
    start, end = timing.landed

    assert end - start >= 4.0 - 0.5 - 1e-9
    assert timing.progress(start) == 1.0 and timing.progress(end) == 1.0
    # The film's joins never overlap the hold.
    assert start >= opening and timing.seconds - end >= closing


def test_the_slot_grows_by_the_motion_the_budget_does_not_cover():
    # A 0.6 s fast part after each half-second fade: 0.85 s more at each end.
    assert _timing(4.0, 0.5, 0.5).seconds == pytest.approx(5.7)
    # A long fade in: the slow part under its last half second, the fast part after it.
    long_in = _timing(4.0, 1.0, 0.5)
    assert long_in.seconds == pytest.approx(6.2)
    assert long_in.progress(0.45) == 0.0 and long_in.progress(1.6) == 1.0


def test_a_slot_that_cuts_in_and_out_holds_still_cells_for_its_budget():
    timing = _timing(4.0, 0.0, 0.0, "none")

    assert timing.seconds == 4.0 and timing.landed == (0.0, 4.0)
    assert cell_pose(1, 0.0, timing) == CellPose()


def test_cells_grow_in_and_shrink_out_the_same_way():
    timing = _timing(4.0, 0.5, 0.5, "grow")

    assert cell_pose(0, 0.0, timing) == CellPose(pytest.approx(0.85), 0.0)
    assert cell_pose(0, 1.1, timing) == CellPose(1.0, 1.0)
    going = cell_pose(0, timing.seconds - 0.45, timing)
    coming = cell_pose(0, 0.45, timing)
    assert going.scale == pytest.approx(coming.scale)
    assert cell_pose(0, timing.seconds, timing).scale == pytest.approx(0.85)


def test_cells_slide_in_across_their_layout_from_opposite_sides_and_out_the_same_way():
    timing = _timing(4.0, 0.5, 0.5)

    def sides(t, count, stacked=False):
        return [cell_pose(i, t, timing, stacked=stacked).away for i in range(count)]

    assert sides(0.0, 2) == [(0.0, -1.0), (0.0, 1.0)]
    assert sides(0.0, 3) == [(0.0, -1.0), (0.0, 1.0), (0.0, -1.0)]
    assert sides(0.0, 2, stacked=True) == [(-1.0, 0.0), (1.0, 0.0)]
    assert sides(2.0, 3) == [(0.0, 0.0)] * 3
    assert sides(timing.seconds, 2) == [(0.0, -1.0), (0.0, 1.0)]
    assert 0 < -sides(timing.seconds - 0.45, 2)[0][1] < 1


def test_a_slide_starts_each_cell_just_out_of_the_frame():
    canvas = (1920, 1080)
    left, right = cell_boxes(canvas, 2)

    # Moved by its own box's way to the edge: its far side just meets the frame's edge.
    assert cell_shift(CellPose(away=(0.0, -1.0)), left, canvas) == (0, -(left.y + left.height))
    assert cell_shift(CellPose(away=(0.0, 1.0)), right, canvas) == (0, canvas[1] - right.y)


def test_a_slot_of_stills_pushes_in_from_the_full_frame():
    start = frame_view(0.0, 4.0, moving=False)
    end = frame_view(4.0, 4.0, moving=False)

    assert start == pytest.approx((0.5, 0.5, 1.0))
    assert end[2] == pytest.approx(1 / 1.06)


def test_a_slot_with_a_video_holds_its_frame():
    assert frame_view(2.0, 4.0, moving=True) == (0.5, 0.5, 1.0)


@pytest.mark.parametrize("canvas", [(640, 360), (360, 640)])
def test_a_slot_of_stills_pushes_inside_each_cell_and_its_frame_stays_put(canvas):
    """The push zooms every picture within its own box; the frame, the gaps and the
    boxes keep their size and place for the whole slot (side by side and stacked)."""
    from immich_memories.processing.shared_slot_renderer import CanvasFrame, _plane

    boxes = cell_boxes(canvas, 2)
    rng = np.random.default_rng(7)
    cells = [
        rng.integers(30, 220, box.width * box.height * 3 // 2, dtype=np.uint8) for box in boxes
    ]
    timing = _timing(entrance="none")
    surface = CanvasFrame(*canvas, ten_bit=False)

    for t in (timing.landed[0], timing.landed[1]):
        frame = surface.blank()
        surface.compose(frame, cells, boxes, t, timing, moving=False)
        view = frame_view(t, timing.seconds, moving=False)
        luma = _plane(frame, *canvas, 0)
        for cell, box in zip(cells, boxes, strict=True):
            pushed = viewed(_plane(cell, box.width, box.height, 0), view)
            shown = luma[box.y : box.y + box.height, box.x : box.x + box.width]
            assert np.array_equal(shown, pushed)
        expected = np.zeros_like(luma)
        wash(
            [
                viewed(_plane(c, b.width, b.height, 0), view)
                for c, b in zip(cells, boxes, strict=True)
            ],
            boxes,
            expected,
        )
        # The frame around the cells is the wash, not a zoomed copy of the composite.
        assert np.array_equal(luma[: boxes[0].y, :], expected[: boxes[0].y, :])
    assert view[2] < 1


def test_the_wash_is_each_cell_s_own_colours_running_together_near_the_gap():
    canvas = (640, 360)
    boxes = cell_boxes(canvas, 2)
    # The left picture light with a darker strip, the right one dark: complementary
    # pictures must not cancel to one mean colour.
    left = np.full((boxes[0].height, boxes[0].width), 200, np.uint8)
    left[:, :20] = 150
    right = np.full((boxes[1].height, boxes[1].width), 40, np.uint8)

    washed = np.zeros((canvas[1], canvas[0]), np.uint8)
    wash([left, right], boxes, washed)

    middle = canvas[1] // 2
    # Each side keeps its own picture's light, the frame included.
    assert washed[middle, 2] > 160 and washed[2, canvas[0] // 4] > 160
    assert washed[middle, canvas[0] - 3] < 70
    # Mixed only near the gap, with no hard edge and no shape left.
    gap = (boxes[0].x + boxes[0].width + boxes[1].x) // 2
    assert 70 < washed[middle, gap] < 170
    assert np.abs(np.diff(washed.astype(int), axis=1)).max() <= 8


def test_a_stacked_wash_runs_down_the_frame():
    canvas = (360, 640)
    boxes = cell_boxes(canvas, 2)
    top = np.full((boxes[0].height, boxes[0].width), 220, np.uint8)
    bottom = np.full((boxes[1].height, boxes[1].width), 30, np.uint8)

    washed = np.zeros((canvas[1], canvas[0]), np.uint8)
    wash([top, bottom], boxes, washed)

    assert washed[3, 180] > 180 and washed[canvas[1] - 4, 180] < 70


def test_a_growing_cell_sits_in_the_middle_of_its_box():
    target = np.zeros((100, 200), np.uint8)
    cell = np.full((100, 100), 255, np.uint8)

    paint_cell(target, cell, CellBox(100, 0, 100, 100), CellPose(scale=0.8), 1)

    assert target[50, 150] == 255
    assert target[5, 150] == 0 and target[50, 105] == 0
    assert target[50, 50] == 0


def test_the_push_enlarges_the_middle_of_the_frame():
    plane = np.zeros((100, 100), np.uint8)
    plane[40:60, 40:60] = 255

    pushed = viewed(plane, (0.5, 0.5, 0.5))

    assert pushed[25, 25] == 0 and pushed[30, 30] == 255


def test_a_fading_cell_mixes_with_what_is_under_it():
    target = np.full((10, 10), 100, np.uint8)

    paint_cell(
        target, np.full((10, 10), 200, np.uint8), CellBox(0, 0, 10, 10), CellPose(opacity=0.5), 1
    )

    assert target[5, 5] == 150


def test_a_sliding_cell_is_cut_at_the_frame_s_edge():
    target = np.zeros((10, 20), np.uint8)

    paint_cell(
        target, np.full((10, 10), 255, np.uint8), CellBox(0, 0, 10, 10), CellPose(), 1, (-6, 0)
    )

    assert target[5, :4].tolist() == [255] * 4 and target[5, 4] == 0
