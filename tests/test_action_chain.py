"""Short pieces of video play between two shots without replacing either one."""

import json
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from scripts import effects_bench

from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.cut import CutShot, SettledCut
from immich_memories.analysis.dynamic.fit import fit_units
from immich_memories.analysis.dynamic.saved import DYNAMIC_PLAN_FILE
from immich_memories.analysis.dynamic.step import production_step
from immich_memories.analysis.dynamic.units import PASSAGE, plan_from, plan_record
from immich_memories.analysis.structure.group_material import ExtraVideo, GroupMaterial
from immich_memories.api.models import AssetType
from immich_memories.config.loader import Config
from immich_memories.db import open_store
from immich_memories.generate_dynamic import cut_as_drawn, with_dynamic_units
from immich_memories.generate_extra_pictures import picture_files
from immich_memories.generate_film_effects import DrawnEffects, FilmEffects
from immich_memories.processing.assembly_config import (
    AssemblySettings,
    standalone_assembly_encoding_plan,
)
from immich_memories.processing.planned_clips import planned_clips
from immich_memories.processing.remote_render_effects import effects_for_worker
from immich_memories.processing.remote_render_plan import planned_cut
from immich_memories.processing.render_worker_abilities import WorkerAbilities
from immich_memories.store import owner_decisions
from tests.test_dynamic_film import Stills, cut  # noqa: F401
from tests.test_generate_extra_pictures import Immich, changed

_DAY = datetime(2031, 1, 1, 12)
_SHOTS = (
    CutShot("first", 6, taken_at=_DAY),
    CutShot("next", 6, taken_at=_DAY + timedelta(hours=1)),
)


def _pieces(count):
    return tuple(
        ExtraVideo(
            f"tap-{n}", _DAY + timedelta(minutes=n + 1), 2.25, 4.25, 3.0, True, 1, "first", False
        )
        for n in range(count)
    )


def _plan(pieces, shots=_SHOTS, *, seed=1):
    cfg = Config(effects={"level": "light"})
    step = production_step(cfg, FilmContext(Path("."), "day", ()))
    assert step is not None
    step = replace(step, seed=seed, material=GroupMaterial(videos=pieces))
    return step.plan(SettledCut(shots, longest_photo=7))


def test_four_sounds_play_in_time_order_over_eight_beats():
    pieces = _pieces(4)
    plan = _plan(pieces[::-1])
    [unit] = plan.units
    assert unit.kind == PASSAGE and unit.effect == "chain"
    assert unit.extra == tuple(piece.asset_id for piece in pieces)
    assert unit.beside == ("first", "next")
    assert unit.beats == 8
    assert not _plan(_pieces(2)).units


def test_an_asked_length_takes_the_time_from_photos_or_plays_the_plain_cut():
    pieces = _pieces(4)
    plan = _plan(pieces)
    [unit] = plan.units
    assert (
        sum(plan.lengths.get(shot.asset_id, shot.seconds) for shot in _SHOTS)
        + unit.beats * plan.beat_seconds
        <= 12
    )
    moving = tuple(replace(shot, moving=True) for shot in _SHOTS)
    assert not _plan(pieces, moving).units


def test_three_sounds_must_belong_to_a_day_in_the_film_and_play_clear_of_speech():
    first, second, third = _pieces(3)
    for changed_piece in (
        replace(third, sound=False),
        replace(third, taken=third.taken + timedelta(days=1)),
        replace(third, ends=third.peak + 0.9),
    ):
        assert not _plan((first, second, changed_piece)).units
    assert not _plan(tuple(replace(p, taken=p.taken + timedelta(days=1)) for p in _pieces(3))).units


def test_one_chain_of_five_at_most_and_a_repeatable_choice():
    pieces = _pieces(8)
    shots = tuple(replace(shot, seconds=7) for shot in _SHOTS)
    plan = _plan(pieces, shots)
    [unit] = plan.units
    assert len(unit.extra) == 5
    assert plan == _plan(pieces, shots)
    assert any(_plan(pieces, shots, seed=n).units[0].extra != unit.extra for n in range(10))
    assert len(_plan(pieces).units[0].extra) == 4  # only four fit the shorter cut
    film = fit_units(SettledCut(shots, 7), plan.units, plan.beat_seconds, departed=unit.extra[:3])
    assert not film.effects
    three = fit_units(SettledCut(shots, 7), plan.units, plan.beat_seconds, departed=unit.extra[:2])
    assert three.effects[0].seconds == pytest.approx(3.6)


@pytest.mark.parametrize("period", [0.5, 0.7])
def test_the_worker_only_plays_sources_still_allowed_and_in_time(cut, tmp_path, period):  # noqa: F811
    params, attempt = cut
    pieces = _pieces(4)
    plan = _plan(pieces)
    [unit] = plan.units
    unit = replace(unit, beside=("chosen-1", "chosen-2"))
    plan = replace(plan, units=(unit,), lengths={})
    (attempt / DYNAMIC_PLAN_FILE).write_text(json.dumps(plan_record(plan)))
    path = attempt / "plan.private.json"
    material = GroupMaterial(videos=pieces)
    path.write_text(
        json.dumps(json.loads(path.read_text()) | {"group_material": material.as_record()})
    )
    assets = {p.asset_id: changed(p.asset_id, type=AssetType.VIDEO) for p in pieces}
    params = replace(params, client=Immich(**assets), beat_period=period)
    params.config.effects.level = "light"
    owner_decisions.decide(open_store(params.config), "tap-0", owner_decisions.NEVER_USE, via="cli")
    params, layout = planned_cut(params)
    sent = effects_for_worker(params, layout, WorkerAbilities(effects=frozenset({"chain"})))
    assert sent["pictures"] == ["tap-1", "tap-2", "tap-3"]
    sent_plan = plan_from(sent["plan"])
    worker = replace(
        params, film_effects=FilmEffects(sent_plan, pictures=frozenset(sent["pictures"]))
    )
    files = picture_files(worker, assets, tmp_path)
    assert list(files) == sent["pictures"]
    _bench(tmp_path)
    for file in files.values():
        file.path.write_bytes((tmp_path / "shot-0.mp4").read_bytes())
    clips = planned_clips(worker, layout["plan"]["clips"], tmp_path)
    settings = AssemblySettings(
        standalone_assembly_encoding_plan(), beat_period=period, target_resolution=(320, 180)
    )
    film, extra = with_dynamic_units(worker, clips, settings, tmp_path, Stills())
    assert extra <= 0
    if period == 0.7:
        # A slower song would play past the end of the checked sound.
        assert not any(clip.extra for clip in film)
        return
    [played] = [clip for clip in film if clip.extra]
    assert not played.is_photo and played.duration == pytest.approx(3.0)
    report = settings.drawn_effects.record(sent_plan)
    replay = DrawnEffects.told(report, sent_plan, clips)
    rows = cut_as_drawn(params, replay, layout, tmp_path)["plan"]["clips"]
    [chain] = [row for row in rows if row["asset_id"] == unit.key]
    assert chain["end"] - chain["start"] == pytest.approx(played.duration)


def _bench(tmp_path):
    photo = next(effects_bench.PICTURES.glob("*.jpg"))
    bench = effects_bench.Bench(
        {"still": photo}, (320, 180), False, False, tmp_path, (effects_bench.VIDEO,)
    )
    effects_bench._two_shots(bench)
    return bench


def test_the_bench_plays_three_pieces_of_two_beats(tmp_path):
    bench = _bench(tmp_path)
    assert effects_bench.measured("chain", bench)["film_seconds"] == pytest.approx(3.6, abs=0.05)
