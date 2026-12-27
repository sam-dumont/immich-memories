"""What a shared slot shows behind its cells, and how it moves (#2468)."""

from dataclasses import replace

import numpy as np
import pytest

from immich_memories.processing import slot_timing
from immich_memories.processing.shot_layout import CellBox, SharedSlot, cell_boxes
from immich_memories.processing.slot_motion import (
    CellPose,
    cell_pose,
    cell_shift,
    paint_cell,
    wash,
)
from immich_memories.processing.slot_timing import (
    ENTRANCES,
    SlotTiming,
    looking_seconds,
    slot_entrances,
    slot_extensions,
    slot_lengths,
)


def _timing(budget=4.0, opening=0.5, closing=0.5, entrance="slide"):
    return SlotTiming.around(budget, opening, closing, entrance)


@pytest.mark.parametrize("entrance", ENTRANCES)
@pytest.mark.parametrize("count", [2, 3])
def test_every_cell_moves_on_the_same_frames(entrance, count):
    """One progress for the whole slot: no cell starts, lands or leaves before another."""
    timing = _timing(opening=0.5, closing=1.0, entrance=entrance)

    for frame in range(round(timing.seconds * 30) + 1):
        poses = [cell_pose(i, frame / 30, timing) for i in range(count)]
        amounts = {(p.opacity, max(abs(p.away[0]), abs(p.away[1]))) for p in poses}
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


@pytest.mark.parametrize("entrance", ENTRANCES)
@pytest.mark.parametrize("opening", [0.0, 0.5])
def test_cells_that_come_with_their_join_never_move_and_last_as_long(entrance, opening):
    moving = _timing(opening=opening, closing=opening, entrance=entrance)
    there = replace(moving, there=True)

    poses = [cell_pose(n, t / 30, there) for n in (0, 1) for t in range(round(4.0 * 30))]

    assert {(pose.opacity, pose.away) for pose in poses} == {(1.0, (0.0, 0.0))}
    assert (there.seconds, there.regions, there.lead) == (
        moving.seconds,
        moving.regions,
        moving.lead,
    )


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
    monkeypatch.setattr(slot_timing, "SLOT_ENTRANCE", "drift")
    slots = [SharedSlot(("a", "b"), 3.0), SharedSlot(("c", "d"), 3.0)]

    assert slot_entrances(slots) == ("drift", "drift")
    assert slot_extensions(slots, 0.5) == {slot: pytest.approx(1.7) for slot in slots}


@pytest.mark.parametrize("entrance", ENTRANCES)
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


@pytest.mark.parametrize("entrance", ENTRANCES)
@pytest.mark.parametrize("join", [0.0, 0.5, 1.0])
@pytest.mark.parametrize("pictures", [2, 3])
def test_a_slot_holds_still_long_enough_to_look_at_each_picture(
    monkeypatch, entrance, join, pictures
):
    monkeypatch.setattr(slot_timing, "SLOT_ENTRANCE", entrance)
    names = tuple("abc"[:pictures])
    slot = SharedSlot.of((name, 3.4, False) for name in names)

    seconds = slot_lengths([slot], join)[slot]

    # A photo's own 3.4 s, and a quarter of it for each photo beside it.
    start, end = SlotTiming(seconds, join, join, entrance).landed
    assert end - start == pytest.approx({2: 4.25, 3: 5.1}[pictures])


def test_the_time_to_look_at_a_slot_follows_the_photos_own_times():
    assert looking_seconds([(4.0, False), (3.0, False)]) == 4.75
    assert looking_seconds([(2.0, False)] * 3) == 3.0
    # A video holds nothing up: past its own end it would freeze.
    assert looking_seconds([(8.0, True), (3.0, False)]) == 3.0
    assert looking_seconds([(8.0, True), (8.0, True)]) == 0.0


def test_a_slot_of_videos_keeps_their_time_and_one_photo_makes_it_wait():
    videos = SharedSlot.of((("a", 2.0, True), ("b", 2.0, True)))
    mixed = SharedSlot.of((("a", 2.0, True), ("b", 2.0, False)))

    assert slot_lengths([videos], 0.5)[videos] == 2.0 + slot_extensions([videos], 0.5)[videos]
    assert slot_lengths([mixed], 0.5)[mixed] > slot_lengths([videos], 0.5)[videos]


def test_a_slot_that_cuts_in_and_out_holds_still_cells_for_its_budget():
    timing = _timing(4.0, 0.0, 0.0, "none")

    assert timing.seconds == 4.0 and timing.landed == (0.0, 4.0)
    assert cell_pose(1, 0.0, timing) == CellPose()


def test_the_entrances_are_static_slide_drift_and_parallax():
    assert set(ENTRANCES) == {"none", "slide", "drift", "parallax"}


def test_cells_drift_in_a_short_way_while_fading_and_out_the_same_way():
    timing = _timing(4.0, 0.5, 0.5, "drift")
    canvas = (1920, 1080)
    left, right = cell_boxes(canvas, 2)

    coming = cell_pose(0, 0.0, timing)
    assert coming.opacity == 0.0 and coming.away == (0.0, -1.0)
    # From 5 % of its own height away, on the slide's sides: never from the frame's edge.
    assert cell_shift(coming, left, canvas) == (0, -2 * round(left.height * 0.05 / 2))
    assert cell_shift(cell_pose(1, 0.0, timing), right, canvas) == (
        0,
        2 * round(right.height * 0.05 / 2),
    )
    halfway = cell_pose(0, 0.9, timing)
    assert halfway.opacity == pytest.approx(1 - abs(halfway.away[1]))
    assert cell_pose(0, 2.0, timing) == CellPose(1.0, (0.0, 0.0), "drift")
    going, back = cell_pose(0, timing.seconds - 0.45, timing), cell_pose(0, 0.45, timing)
    assert going.opacity == pytest.approx(back.opacity)
    assert going.away == pytest.approx(back.away)


def test_a_parallax_cell_slides_like_a_slide_while_its_picture_runs_the_other_way():
    timing = _timing(4.0, 0.5, 0.5, "parallax")
    slide = _timing(4.0, 0.5, 0.5, "slide")
    canvas = (1920, 1080)
    box = cell_boxes(canvas, 2)[0]
    for t in (0.2, 0.7, 1.0):
        assert cell_pose(0, t, timing).away == cell_pose(0, t, slide).away
        pose = cell_pose(0, t, timing)
        assert cell_shift(pose, box, canvas) == cell_shift(cell_pose(0, t, slide), box, canvas)

    # A picture with a bright band in its middle row: coming down from the top, the cell
    # shows its picture lower than it lands, so the picture runs up, against the cell,
    # and is plain once landed.
    picture = np.zeros((200, 100), np.uint8)
    picture[100, :] = 255
    target = np.zeros((200, 100), np.uint8)
    on_way = CellPose(1.0, (0.0, -0.8), "parallax")
    paint_cell(target, picture, CellBox(0, 0, 100, 200), on_way, 1)
    band = int(np.argmax(target[:, 50]))
    assert 100 < band <= 100 + 200 * 0.07
    landed = np.zeros_like(target)
    paint_cell(landed, picture, CellBox(0, 0, 100, 200), CellPose(1.0, (0.0, 0.0), "parallax"), 1)
    assert np.array_equal(landed, picture)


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


@pytest.mark.parametrize("canvas", [(640, 360), (360, 640)])
def test_the_frame_and_the_cells_never_move_while_the_pictures_do(canvas):
    """Each box shows exactly its cell's picture (a photo's own move is in that picture)
    and the frame around them is the wash, at every landed frame, side by side and
    stacked."""
    from immich_memories.processing.shared_slot_renderer import CanvasFrame, _plane

    boxes = cell_boxes(canvas, 2)
    rng = np.random.default_rng(7)
    timing = _timing(entrance="none")
    surface = CanvasFrame(*canvas, ten_bit=False)

    for t in (timing.landed[0], timing.landed[1]):
        cells = [
            rng.integers(30, 220, box.width * box.height * 3 // 2, dtype=np.uint8) for box in boxes
        ]
        frame = surface.blank()
        surface.compose(frame, cells, boxes, t, timing)
        luma = _plane(frame, *canvas, 0)
        planes = [_plane(c, b.width, b.height, 0) for c, b in zip(cells, boxes, strict=True)]
        for picture, box in zip(planes, boxes, strict=True):
            shown = luma[box.y : box.y + box.height, box.x : box.x + box.width]
            assert np.array_equal(shown, picture)
        expected = np.zeros_like(luma)
        wash(planes, boxes, expected)
        assert np.array_equal(luma[: boxes[0].y, :], expected[: boxes[0].y, :])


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
