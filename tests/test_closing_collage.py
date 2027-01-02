"""The closing wall repeats pictures while every selected shot keeps its place."""

import json
import subprocess
from dataclasses import replace

import numpy as np
import pytest

from immich_memories.analysis.dynamic.closing_collage import closing_collage
from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.cut import CutShot, SettledCut
from immich_memories.analysis.dynamic.fit import fit_units
from immich_memories.analysis.dynamic.group_places import without_a_place
from immich_memories.analysis.dynamic.many_pictures import group_unit
from immich_memories.analysis.dynamic.render_budget import RenderBudget
from immich_memories.analysis.dynamic.saved import keep_dynamic_plan
from immich_memories.analysis.dynamic.step import DynamicStep, production_step
from immich_memories.analysis.dynamic.units import Picture, plan_from, plan_record
from immich_memories.analysis.facts.subject_framing import FaceBox
from immich_memories.analysis.runtime.group_counts import count_extra_pictures
from immich_memories.analysis.structure.group_material import GroupScreen
from immich_memories.config.loader import Config
from immich_memories.generate_dynamic import with_dynamic_units
from immich_memories.operations.candidate_fates import CandidateFates
from immich_memories.processing import memory_budget
from immich_memories.processing.assembly_config import (
    AssemblyClip,
    AssemblySettings,
    standalone_assembly_encoding_plan,
)
from immich_memories.processing.group_grids import SPLIT, WALL
from immich_memories.processing.group_scene import ScenePicture
from immich_memories.tracking.timing import collecting
from tests.integration.features.hdr_films import frames_of
from tests.render_workers import with_worker
from tests.test_dynamic_film import Stills
from tests.test_dynamic_plan import Maker
from tests.test_editorial_owner_edits import original_params
from tests.test_group_places import _pairs
from tests.test_many_pictures import _film


def _step(tmp_path, level="light", orientation="portrait"):
    config = Config()
    config.effects.level = level
    return production_step(
        config, FilmContext(tmp_path, "year_in_review", (), orientation=orientation)
    )


def _cut(count=9):
    shots = tuple(CutShot(f"shot-{n}", 4.0, favourite=True) for n in range(count))
    return SettledCut(shots, 6.5)


def test_nine_photos_close_on_one_wall_without_losing_any_shot(tmp_path):
    cut = _cut()
    plan = _step(tmp_path).plan(cut)
    [wall] = [unit for unit in plan.units if unit.effect == WALL]
    assert wall.chosen == (cut.shots[-1].asset_id,)
    assert set(wall.extra) == {shot.asset_id for shot in cut.shots[:-1]}
    restored = plan_from(plan_record(plan))
    film = fit_units(cut, restored.units, restored.beat_seconds, lengths=restored.lengths)
    assert not film.refused
    assert [row.shots for row in film.sequence if row.shots] == [(s.asset_id,) for s in cut.shots]
    assert film.sequence[-1].unit == wall
    assert film.extra <= 0.000001
    assert all(seconds >= cut.shortest_photo for seconds in film.lengths.values())


def _screen_with_faces_apart(key):
    # The full photo shows both faces. An upright tile must cut one off.
    faces = tuple(FaceBox(x, 0.4, x + 0.1, 0.6, named=True) for x in (0.05, 0.85))

    def picture(asset_id, _box):
        return ScenePicture(4 / 3, faces if asset_id == key else (), key=asset_id)

    return GroupScreen((720, 1280), picture)


def test_the_wall_swaps_an_earlier_shot_whose_faces_would_be_cut(tmp_path):
    cut = _cut(23)
    step = _step(tmp_path)
    [first] = step.plan(cut).units
    wide = first.extra[0]
    screen = _screen_with_faces_apart(wide)
    step = replace(step, material=replace(cut.material, screen=screen))

    [wall] = step.plan(cut).units

    assert wide not in wall.repeated
    assert len(wall.repeated) == len(first.repeated) == 19
    assert first.repeated - wall.repeated == {wide}
    assert wall.chosen == first.chosen and wall.beats == first.beats
    assert step.plan(cut).units == (wall,)
    assert not without_a_place(wall, replace(cut, material=step.material, beat_seconds=0.6))


def test_the_wall_can_use_a_smaller_grid_when_no_shot_can_take_a_place(tmp_path):
    cut = _cut(12)
    screen = _screen_with_faces_apart("shot-2")
    step = replace(_step(tmp_path), material=replace(cut.material, screen=screen))

    [wall] = step.plan(cut).units

    assert len(wall.repeated) == 8 and "shot-2" not in wall.repeated
    assert wall.chosen == ("shot-11",)


@pytest.mark.parametrize(("count", "wide"), [(9, "shot-4"), (23, "shot-22")])
def test_the_wall_needs_its_last_shot_and_eight_earlier_ones_that_fit(tmp_path, count, wide):
    cut = _cut(count)
    screen = _screen_with_faces_apart(wide)
    step = replace(_step(tmp_path), material=replace(cut.material, screen=screen))

    assert not step.plan(cut).units


def test_the_wall_keeps_its_shots_when_a_filler_cannot_be_shown(tmp_path):
    cut = _film(10, extras_a_day=1)
    first = cut.material.extras[0].asset_id
    screen = _screen_with_faces_apart(first)
    maker = closing_collage(FilmContext(tmp_path, "day", (), orientation="portrait"))
    step = DynamicStep(cut.seed, (maker,), replace(cut.material, screen=screen))

    [wall] = step.plan(cut).units

    assert len(wall.repeated) == 9
    assert set(wall.added) == {row.asset_id for row in cut.material.extras[1:3]}


@pytest.mark.parametrize("count", [5, 8])
def test_too_few_shots_for_a_wall(tmp_path, count):
    assert not any(unit.effect == WALL for unit in _step(tmp_path).plan(_cut(count)).units)


def test_classic_has_no_step(tmp_path):
    assert _step(tmp_path, "off") is None


def test_the_closing_wall_needs_room_to_draw_just_like_an_ordinary_wall(tmp_path, monkeypatch):
    budget = memory_budget.MemoryBudget(2 * 2**30, "container limit")
    monkeypatch.setattr(memory_budget, "memory_budget", lambda: budget)
    film = FilmContext(tmp_path, "trip", (), orientation="portrait", canvas=(1080, 1920))
    assert closing_collage(film) is None


def test_auto_uses_the_workers_abilities_even_when_the_client_is_too_small(tmp_path, monkeypatch):
    # WHY: a small container asks a separate worker to draw the wall.
    budget = memory_budget.MemoryBudget(2 * 2**30, "container limit")
    monkeypatch.setattr(memory_budget, "memory_budget", lambda: budget)
    film = FilmContext(tmp_path, "day", (), orientation="portrait", canvas=(1080, 1920))
    config = Config(effects={"level": "auto"})
    with_worker(config, [SPLIT])
    assert not production_step(config, film).plan(_cut()).units
    with_worker(config, [WALL])
    [unit] = production_step(config, film).plan(_cut()).units
    assert unit.effect == WALL and unit.key == "shot-8"


def test_auto_chooses_eight_new_pictures_over_eight_repeats_at_the_same_price(tmp_path):
    cut = _film(9, extras_a_day=8)
    # Give the cut time for both walls, so only the render budget decides.
    cut = replace(cut, shots=tuple(replace(shot, seconds=5) for shot in cut.shots))
    closing = closing_collage(FilmContext(tmp_path, "day", (), orientation="portrait"))
    extras = [row for row in cut.material.extras if row.beside == "shot-2"]
    fresh = group_unit(WALL, Picture("shot-2"), extras, {"seed": 1})
    step = DynamicStep(1, (closing, Maker(fresh)), cut.material, may_grow=0)

    def planned(seconds):
        budget = RenderBudget(seconds, 2, 1)
        return replace(step, budget=lambda _: budget).plan(cut).units

    # Two equal walls, at 25.84 seconds each. Neither is free.
    assert not planned(25)
    [winner] = planned(26)
    assert winner.key == "shot-2" and len(winner.added) == 8
    ordinary, last = planned(52)
    assert ordinary == winner
    assert len(last.repeated) == 8 and not last.added


def test_auto_can_slide_an_earlier_pair_and_repeat_both_in_the_closing_wall(tmp_path):
    step, cut = _pairs(tmp_path, level="auto")
    more = (CutShot("next", 4, moving=True), CutShot("last", 4, moving=True))
    cut = replace(cut, shots=(*cut.shots, *more), allowed_seconds=34)
    plan = replace(step, budget=lambda _: RenderBudget(50, 2, 1)).plan(cut)
    split, wall = plan.units
    assert split.effect == SPLIT and split.chosen == ("early", "lead")
    assert wall.effect == WALL and wall.chosen == ("last",)
    assert set(split.chosen) <= wall.repeated
    film = fit_units(cut, plan.units, plan.beat_seconds, lengths=plan.lengths)
    assert [key for row in film.sequence for key in row.shots] == [s.asset_id for s in cut.shots]


def test_live_photo_counts_once_and_last_video_keeps_its_whole_window(tmp_path):
    cut = _cut()
    live = replace(cut.shots[0], moving=True, can_stand=True)
    video = replace(cut.shots[-1], moving=True, seconds=3.0)
    step = _step(tmp_path)
    short = replace(cut, shots=(live, *cut.shots[2:-1], video))
    assert not any(unit.effect == WALL for unit in step.plan(short).units)
    mixed = replace(cut, shots=(live, *cut.shots[1:-1], video))
    plan = step.plan(mixed)
    film = fit_units(mixed, plan.units, plan.beat_seconds)
    last = film.sequence[-1]
    assert last.unit.effect == WALL
    assert last.seconds == video.seconds
    assert last.shots == (video.asset_id,)
    assert last.unit.extra.count(live.asset_id) == 1


def test_only_the_closing_wall_may_reuse_selected_shots(tmp_path):
    cut = _cut()
    [unit] = [unit for unit in _step(tmp_path).plan(cut).units if unit.effect == WALL]
    ordinary = replace(unit, pictures=tuple(replace(p, options={}) for p in unit.pictures))
    for rejected in (ordinary, replace(unit, effect="mosaic")):
        assert fit_units(cut, [rejected], 0.6).refused
    # A saved wall cannot bring back a removed shot or move in front of a new one.
    for changed in (cut.shots[1:], (*cut.shots, CutShot("later", 4.0))):
        film = fit_units(replace(cut, shots=changed), [unit], 0.6)
        assert not film.effects


def test_only_the_last_shot_is_reserved_and_a_map_or_shared_screen_keeps_it(tmp_path):
    cut = _cut()
    maker = closing_collage(FilmContext(tmp_path, "trip", (), orientation="portrait"))
    last = cut.shots[-1]
    assert not list(maker.units(replace(cut, taken=frozenset({last.asset_id}))))
    slot = (cut.shots[-2].asset_id, last.asset_id)
    sharing = (*cut.shots[:-2], *(replace(s, slot=slot) for s in cut.shots[-2:]))
    assert not list(maker.units(replace(cut, shots=sharing)))
    cut = replace(cut, taken=frozenset({cut.shots[0].asset_id}))
    [wall] = maker.units(cut)
    assert cut.shots[0].asset_id in wall.repeated


def test_ten_shots_borrow_just_two_vetted_photos_to_fill_the_last_row(tmp_path):
    cut = _film(10, extras_a_day=1, cards={6: "month_divider_2"})
    maker = closing_collage(FilmContext(tmp_path, "trip", (), orientation="portrait"))
    plan = DynamicStep(cut.seed, (maker,), cut.material).plan(cut)
    [wall] = plan.units
    assert len(wall.pictures) == 12
    assert wall.repeated == {shot.asset_id for shot in cut.shots[:-1]}
    assert len(wall.added) == 2
    assert set(wall.added) <= {photo.asset_id for photo in cut.material.extras}
    another = DynamicStep(cut.seed + 1, (maker,), cut.material).plan(cut)
    assert wall.extra != another.units[0].extra


def test_repeated_shots_keep_their_time_in_the_cut_and_are_not_counted_as_new(tmp_path):
    cut = _film(10, extras_a_day=1)
    maker = closing_collage(FilmContext(tmp_path, "trip", (), orientation="portrait"))
    plan = keep_dynamic_plan(lambda: DynamicStep(1, (maker,), cut.material), lambda: cut, tmp_path)
    carriers = [
        {
            "asset_id": s.asset_id,
            "kind": "still",
            "seconds": s.seconds,
            "taken": s.taken_at.isoformat(),
        }
        for s in cut.shots
    ]
    (tmp_path / "plan.private.json").write_text(json.dumps({"carriers": carriers}))
    with collecting() as collected:
        count_extra_pictures(cut.material.as_record(), plan)
    assert collected.diagnostics["extra_pictures"]["used"] == 2
    fates = CandidateFates.read(tmp_path)
    assert fates.describe("shot-0").startswith("In the cut at")
    assert fates.describe(plan.units[0].added[0]).startswith("Shown with other pictures")


def test_nine_videos_replay_only_the_windows_selected(tmp_path):
    # Red before the window, blue inside it. All the film's shots have the same test file.
    path = tmp_path / "source.mp4"
    inputs = ["-f", "lavfi", "-i", "color=red:s=192x192:r=10:d=1"]
    blue = "color=blue:s=192x192:r=10:d=3,geq=lum='if(mod(N,2),128,60)':cb=205:cr=120"
    inputs += ["-f", "lavfi", "-i", blue]
    inputs += ["-f", "lavfi", "-i", "sine=f=800:d=4"]
    filters = ["-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0", "-map", "2:a"]
    subprocess.run(["ffmpeg", "-v", "error", *inputs, *filters, path], check=True)
    cut = replace(_cut(), shots=tuple(CutShot(f"take-{i}", 3.0, moving=True) for i in range(9)))
    maker = closing_collage(FilmContext(tmp_path, "trip", (), orientation="square"))
    keep_dynamic_plan(lambda: DynamicStep(1, (maker,)), lambda: cut, tmp_path)
    params = replace(original_params(tmp_path), editorial_attempt_dir=tmp_path, photo_fps=10)
    params.config.effects.level = "light"
    settings = AssemblySettings(standalone_assembly_encoding_plan(), target_resolution=(192, 192))
    clips = [AssemblyClip(path, s.seconds, input_seek=1.0, asset_id=s.asset_id) for s in cut.shots]
    result, extra = with_dynamic_units(params, clips, settings, tmp_path, Stills())
    assert extra == 0
    assert result[:-1] == clips[:-1]
    assert result[-1].path != path and not result[-1].is_photo
    assert result[-1].duration == 3.0 and result[-1].input_seek == 0
    frames = frames_of(result[-1].path)
    assert (frames[[2, 25], ..., 1] > 610).mean() > 0.8
    # The square grid keeps the final shot at its centre. Uniform blue changes
    # brightness on every frame, so the pullback alone can never pass this check.
    assert len(frames) == 30
    assert np.abs(np.diff(frames[:, 48, 48, 0])).min() > 100
