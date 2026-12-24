"""Which neighbouring shots share one slot of the canvas, and where their cells sit (#2468)."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from immich_memories.analysis.runtime.plan import EditorialSelection
from immich_memories.api.models import AssetType, ExifInfo
from immich_memories.config.loader import Config
from immich_memories.generate import GenerationParams
from immich_memories.generate_shot_layout import shot_layout
from immich_memories.processing import shot_layout as shot_layout_module
from immich_memories.processing.assembly_config import AssemblyClip
from immich_memories.processing.film_timeline import measure_film_timeline, shots_shown
from immich_memories.processing.join_policy import ShotFacts
from immich_memories.processing.shot_layout import (
    SHARED_PAGE_SHARE,
    LayoutShot,
    SharedSlot,
    ShotLayout,
    cell_boxes,
    plan_shot_layout,
)
from tests.conftest import make_clip

LANDSCAPE = (1920, 1080)
PORTRAIT = (1080, 1920)
NOON = datetime(2024, 6, 1, 12, 0, tzinfo=UTC)


def _shot(
    asset_id: str,
    size: tuple[int, int] = (1080, 1920),
    *,
    minutes: float = 0.0,
    seconds: float = 3.0,
    moving: bool = False,
    place: tuple[float, float] | None = None,
) -> LayoutShot:
    facts = ShotFacts(taken_at=NOON + timedelta(minutes=minutes), place=place)
    return LayoutShot(asset_id, size[0], size[1], seconds, moving, facts)


@pytest.fixture(autouse=True)
def _every_slot_allowed(monkeypatch):
    """The pairing rules on their own: the share of shared pages has tests of its own."""
    monkeypatch.setattr(shot_layout_module, "SHARED_PAGE_SHARE", 1.0)


def _ids(layout: ShotLayout) -> list[tuple[str, ...]]:
    return [slot.asset_ids for slot in layout.slots]


def test_two_portrait_stills_of_one_moment_share_a_landscape_slot():
    layout = plan_shot_layout(
        [_shot("a", (1536, 2048)), _shot("b", (1536, 2048), minutes=2)], LANDSCAPE, "blur"
    )

    assert _ids(layout) == [("a", "b")]


@pytest.mark.parametrize("look", ["blur", "crop", "auto"])
def test_every_look_but_fit_pairs(look):
    shots = [_shot("a"), _shot("b", minutes=1)]

    assert _ids(plan_shot_layout(shots, LANDSCAPE, look)) == [("a", "b")]


def test_fit_keeps_every_shot_alone():
    shots = [_shot("a"), _shot("b", minutes=1)]

    assert plan_shot_layout(shots, LANDSCAPE, "fit").slots == ()


def test_shots_of_different_moments_stay_alone():
    by_time = [_shot("a"), _shot("b", minutes=30)]
    by_place = [_shot("a", place=(48.85, 2.35)), _shot("b", minutes=1, place=(48.95, 2.35))]
    by_day = [_shot("a"), _shot("b", minutes=24 * 60)]

    for shots in (by_time, by_place, by_day):
        assert plan_shot_layout(shots, LANDSCAPE, "blur").slots == ()


def test_the_same_place_or_the_same_people_hold_a_day_s_shots_together():
    home = (48.85, 2.35)
    same_place = [_shot("a", place=home), _shot("b", minutes=300, place=home)]
    same_person = [
        replace(_shot("a"), people=frozenset({"kid"})),
        replace(_shot("b", minutes=300), people=frozenset({"kid", "dad"})),
    ]

    assert _ids(plan_shot_layout(same_place, LANDSCAPE, "blur")) == [("a", "b")]
    assert _ids(plan_shot_layout(same_person, LANDSCAPE, "blur")) == [("a", "b")]


def test_a_landscape_shot_between_two_portraits_keeps_them_apart():
    shots = [_shot("a"), _shot("wide", (1920, 1080), minutes=1), _shot("b", minutes=2)]

    assert plan_shot_layout(shots, LANDSCAPE, "blur").slots == ()


def test_three_neighbours_share_a_slot_before_two_whatever_their_shape():
    """Three cells come close to 9:16, so three portraits fill them with little crop."""
    slender = [_shot(name, (1080, 1920), minutes=i) for i, name in enumerate("abcd")]
    three_four = [_shot(name, (1536, 2048), minutes=i) for i, name in enumerate("abc")]

    assert _ids(plan_shot_layout(slender, LANDSCAPE, "blur")) == [("a", "b", "c")]
    assert _ids(plan_shot_layout(three_four, LANDSCAPE, "blur")) == [("a", "b", "c")]


def test_landscape_shots_stack_on_a_portrait_canvas():
    shots = [_shot("a", (1920, 1080)), _shot("b", (1920, 1080), minutes=1), _shot("c")]

    assert _ids(plan_shot_layout(shots, PORTRAIT, "blur")) == [("a", "b")]


def test_a_square_canvas_pairs_nothing():
    shots = [_shot("a"), _shot("b", minutes=1)]

    assert plan_shot_layout(shots, (1080, 1080), "blur").slots == ()


@pytest.mark.parametrize(
    ("first", "second", "together"),
    [
        ((6.0, True), (5.0, True), True),
        ((8.0, True), (4.0, True), False),
        ((5.0, True), (3.0, False), True),
        ((8.0, True), (3.0, False), False),
        ((2.0, False), (6.0, False), True),
    ],
)
def test_lengths_decide_whether_two_shots_hold_together(first, second, together):
    shots = [
        _shot("a", seconds=first[0], moving=first[1]),
        _shot("b", minutes=1, seconds=second[0], moving=second[1]),
    ]

    layout = plan_shot_layout(shots, LANDSCAPE, "blur")

    assert bool(layout.slots) is together
    if together:
        assert layout.slots[0].seconds == max(first[0], second[0])


def test_cells_sit_in_a_frame_of_two_percent_and_four_between_them():
    for canvas, count in [(LANDSCAPE, 2), (LANDSCAPE, 3), ((3840, 2160), 2), (PORTRAIT, 3)]:
        boxes = cell_boxes(canvas, count)
        across = canvas[0] > canvas[1]
        long_side, short_side = (canvas[0], canvas[1]) if across else (canvas[1], canvas[0])
        starts = [box.x if across else box.y for box in boxes]
        sizes = [box.width if across else box.height for box in boxes]
        assert len(boxes) == count
        for box in boxes:
            assert all(value % 2 == 0 for value in (box.x, box.y, box.width, box.height))
        frame = starts[0]
        # 2 % of the short side on all four edges, 4 % between two cells.
        assert frame % 2 == 0 and 0.018 * short_side <= frame <= 0.022 * short_side
        assert long_side - starts[-1] - sizes[-1] == frame
        for box in boxes:
            across_start, depth = (box.y, box.height) if across else (box.x, box.width)
            assert across_start == frame and depth == short_side - 2 * frame
        assert max(sizes) - min(sizes) <= 2
        for start, size, following in zip(starts, sizes, starts[1:], strict=False):
            assert following - start - size == 2 * frame


def test_cells_on_1080p_come_close_to_the_shots_they_hold():
    two = cell_boxes(LANDSCAPE, 2)[0]
    three = cell_boxes(LANDSCAPE, 3)[0]

    assert (two.width, two.height) == (916, 1036)
    # Three cells are within a few percent of 9:16: a phone video barely crops.
    assert abs(three.width / three.height - 9 / 16) < 0.03


def test_a_slot_counts_its_longest_shot_once_on_screen():
    slot = SharedSlot.of((("a", 5.0, False), ("b", 3.0, False)))
    layout = ShotLayout(LANDSCAPE, (slot,))

    assert layout.screen_seconds([("a", 5.0), ("b", 3.0), ("c", 4.0)]) == 9.0
    assert layout.cell_of("b") == cell_boxes(LANDSCAPE, 2)[1]
    assert layout.cell_of("c") is None
    assert layout.identity("a") == {
        "cell": [916, 1036],
        "seconds": 5.0,
        "settled": 5.75,
        "fill": "crop to fill, moving for the longest slot",
    }


def _photo(asset_id: str, minutes: float, size: tuple[int, int] = (3024, 4032)):
    clip = make_clip(asset_id, width=size[0], height=size[1], file_created_at=NOON)
    asset = clip.asset.model_copy(
        update={
            "type": AssetType.IMAGE,
            "file_created_at": NOON + timedelta(minutes=minutes),
            "exif_info": ExifInfo(latitude=48.85, longitude=2.35),
        }
    )
    return clip.model_copy(update={"asset": asset})


def _params(tmp_path: Path, clips, **values) -> GenerationParams:
    config = Config()
    config.photos.duration = 3.0
    return GenerationParams(
        clips=clips,
        output_path=tmp_path / "film.mp4",
        config=config,
        output_resolution="1080p",
        output_orientation="landscape",
        **values,
    )


def test_the_run_pairs_its_portrait_photos_on_a_landscape_film(tmp_path):
    # The third is the next day's: another occasion.
    params = _params(tmp_path, [_photo("a", 0), _photo("b", 3), _photo("c", 30 * 60)])

    layout = shot_layout(params)

    assert _ids(layout) == [("a", "b")]
    assert layout.canvas == LANDSCAPE
    assert layout.slots[0].seconds == 3.0


def test_a_turned_video_is_read_as_it_plays(tmp_path):
    wide = make_clip("v", width=1920, height=1080, duration=4.0, file_created_at=NOON)
    params = _params(tmp_path, [wide, _photo("p", 1)], clip_rotations={"v": 90})
    params.editorial_selections = (EditorialSelection("v", 0.0, 4.0),)

    assert _ids(shot_layout(params)) == [("v", "p")]


def test_a_render_plan_s_slots_are_kept_as_given(tmp_path):
    # The third is the next day's: another occasion.
    params = _params(tmp_path, [_photo("a", 0), _photo("b", 3), _photo("c", 30 * 60)])

    assert _ids(shot_layout(params, [["b", "c"]])) == [("b", "c")]
    assert shot_layout(params, []).slots == ()


def test_the_budget_counts_a_slot_once(tmp_path, monkeypatch):
    from immich_memories.generate_timeline import apply_final_content_budget
    from immich_memories.processing import slot_timing
    from immich_memories.processing.timeline_budget import TimelinePlan

    monkeypatch.setattr(slot_timing, "SLOT_ENTRANCE", "none")

    params = _params(
        tmp_path,
        [make_clip("x")],
        target_duration_seconds=10.0,
        # The slot's 5 s, its cells' fade in and out (0.6 s each end), and "c".
        timeline_plan=TimelinePlan(10.0, 9.2, 0.0, 0.0, 0.0, 2.0, 0),
        shot_layout=ShotLayout(LANDSCAPE, (SharedSlot(("a", "b"), 5.0),)),
    )
    clips = [
        AssemblyClip(tmp_path / f"{name}.mp4", seconds, asset_id=name)
        for name, seconds in [("a", 5.0), ("b", 5.0), ("c", 3.0)]
    ]

    assert apply_final_content_budget(params, clips) == clips


def test_the_time_to_look_at_a_slot_s_pictures_costs_no_shot_and_warns_of_nothing(tmp_path):
    from immich_memories.generate_timeline import (
        apply_final_content_budget,
        validate_final_duration,
    )
    from immich_memories.processing.slot_timing import slot_lengths
    from immich_memories.processing.timeline_budget import TimelinePlan

    slot = SharedSlot.of((name, 3.5, False) for name in "abc")
    params = _params(
        tmp_path,
        [make_clip("x")],
        target_duration_seconds=60.0,
        # Full to the second: three photos on one screen, and another alone.
        timeline_plan=TimelinePlan(60.0, 7.5, 52.5, 0.0, 0.0, 2.0, 0),
        shot_layout=ShotLayout(LANDSCAPE, (slot,)),
    )
    clips = [
        AssemblyClip(tmp_path / f"{name}.mp4", seconds, asset_id=name, is_photo=True)
        for name, seconds in [("a", 3.5), ("b", 3.5), ("c", 3.5), ("d", 4.0)]
    ]

    assert apply_final_content_budget(params, clips) == clips
    longer = slot_lengths([slot], 0.5)[slot] - 3.5
    assert longer > 1.5
    assert validate_final_duration(params, 60.0 + longer) is None


def test_the_film_timeline_counts_shared_slots_and_their_shots():
    cells = (
        AssemblyClip(Path("a.mp4"), 3.0, asset_id="a"),
        AssemblyClip(Path("b.mp4"), 3.0, asset_id="b"),
    )
    shared = replace(cells[0], path=Path("ab.mp4"), cells=cells)
    alone = AssemblyClip(Path("c.mp4"), 4.0, asset_id="c")
    title = AssemblyClip(Path("t.mp4"), 2.0, asset_id="title_screen", is_title_screen=True)

    timeline = measure_film_timeline(
        [title, shared, alone], SimpleNamespace(title_duration=2.0, month_divider_duration=2.0)
    )

    assert (timeline.shared_slots, timeline.shared_shots) == (1, 2)
    assert timeline.content_seconds == 7.0
    assert "2 shots in 1 shared slots" in timeline.describe()
    assert shots_shown([title, shared, alone]) == 3


def test_a_video_whose_centre_crop_would_cut_a_face_stays_out_of_a_pair():
    """A pair's cell crops a 9:16 video's top and bottom fifth; a third barely crops it."""
    high_face = ((0.4, 0.05, 0.6, 0.15),)
    videos = [
        replace(_shot(name, minutes=i, moving=True), faces=high_face) for i, name in enumerate("ab")
    ]
    trio = [
        replace(_shot(name, minutes=i, moving=True), faces=((0.4, 0.3, 0.6, 0.45),))
        for i, name in enumerate("abc")
    ]
    centred = [
        replace(_shot(name, minutes=i, moving=True), faces=((0.4, 0.4, 0.6, 0.55),))
        for i, name in enumerate("ab")
    ]

    assert plan_shot_layout(videos, LANDSCAPE, "blur").slots == ()
    assert _ids(plan_shot_layout(trio, LANDSCAPE, "blur")) == [("a", "b", "c")]
    assert _ids(plan_shot_layout(centred, LANDSCAPE, "blur")) == [("a", "b")]


def test_a_still_pairs_when_its_crop_can_hold_its_faces_together():
    """A still's crop moves to its faces: a face near the top is fine, two faces wider
    apart than the crop are not (the still would keep its bands)."""
    near_the_top = [
        replace(_shot(name, minutes=i), faces=((0.4, 0.0, 0.6, 0.1),))
        for i, name in enumerate("ab")
    ]
    apart = ((0.4, 0.05, 0.6, 0.15), (0.4, 0.8, 0.6, 0.9))
    spread = [replace(_shot("a"), faces=apart), _shot("b", minutes=1)]

    assert _ids(plan_shot_layout(near_the_top, LANDSCAPE, "blur")) == [("a", "b")]
    assert plan_shot_layout(spread, LANDSCAPE, "blur").slots == ()


def test_two_takes_of_one_picture_never_share_a_slot():
    shots = [_shot("a"), replace(_shot("b", minutes=0.1), repeats=frozenset({"a"}))]

    assert plan_shot_layout(shots, LANDSCAPE, "blur").slots == ()


def test_a_repeat_two_cells_apart_keeps_the_trio_to_a_pair():
    shots = [
        _shot("a"),
        _shot("b", minutes=1),
        replace(_shot("c", minutes=2), repeats=frozenset({"a"})),
    ]

    assert _ids(plan_shot_layout(shots, LANDSCAPE, "blur")) == [("a", "b")]


def _film(pairs: int, singles_between: int) -> list[LayoutShot]:
    """``pairs`` pairable portrait pairs, each followed by landscape shots on its own."""
    shots: list[LayoutShot] = []
    for day in range(pairs):
        minutes = day * 24 * 60
        shots += [_shot(f"p{day}a", minutes=minutes), _shot(f"p{day}b", minutes=minutes + 1)]
        shots += [
            _shot(f"l{day}-{n}", LANDSCAPE, minutes=minutes + 2 + n) for n in range(singles_between)
        ]
    return shots


@pytest.mark.parametrize(("pairs", "singles_between"), [(10, 0), (10, 2), (6, 5), (3, 20)])
def test_shared_slots_stay_a_minority_of_the_film_s_pages(monkeypatch, pairs, singles_between):
    monkeypatch.setattr(shot_layout_module, "SHARED_PAGE_SHARE", SHARED_PAGE_SHARE)
    shots = _film(pairs, singles_between)

    layout = plan_shot_layout(shots, LANDSCAPE, "blur")

    pages = len(shots) - len(layout.slots)
    assert len(layout.slots) <= pages * SHARED_PAGE_SHARE
    # As many as the share allows: one more would break it.
    if len(layout.slots) < pairs:
        assert len(layout.slots) + 1 > (pages - 1) * SHARED_PAGE_SHARE


def test_the_slots_the_share_keeps_are_spread_across_the_film(monkeypatch):
    monkeypatch.setattr(shot_layout_module, "SHARED_PAGE_SHARE", SHARED_PAGE_SHARE)

    layout = plan_shot_layout(_film(10, 2), LANDSCAPE, "blur")

    kept = [int(slot.asset_ids[0][1:-1]) for slot in layout.slots]
    assert kept[0] < 3 and kept[-1] > 6
