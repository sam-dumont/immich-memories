"""A month film can show four earlier days before a photo near its middle."""

from dataclasses import replace
from datetime import datetime
from pathlib import Path

import numpy as np
import pytest

from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.cut import CutShot, SettledCut
from immich_memories.analysis.dynamic.rules import check_dates
from immich_memories.analysis.dynamic.step import production_step
from immich_memories.analysis.facts.framing_target import PictureFaces
from immich_memories.analysis.structure.group_material import ExtraPicture, FilmPhoto, GroupMaterial
from immich_memories.config.loader import Config
from immich_memories.generate import GenerationParams
from immich_memories.generate_dynamic import Studio, UnitToDraw
from immich_memories.generate_groups import GroupPictures, Loaded, draw_group
from immich_memories.photos.photo_pipeline import FilmStill
from immich_memories.processing.assembly_config import (
    AssemblyClip,
    AssemblySettings,
    standalone_assembly_encoding_plan,
)
from immich_memories.processing.group_grids import STILLS
from immich_memories.timeperiod import DateRange


def _film(days=(1, 6, 17, 30), extras=(6, 12, 8, 8, 5, 2, 19, 21), *, orientation="portrait"):
    shots = tuple(
        CutShot(f"shot-{n}", seconds, taken_at=datetime(2031, 1, day, 12))
        for n, (day, seconds) in enumerate(zip(days, (4, 4, 6, 5), strict=True))
    )
    photos = tuple(
        FilmPhoto(shot.asset_id, shot.taken_at, "", n, shot.seconds, False, "portrait")
        for n, shot in enumerate(shots)
    )
    # As in the library, the best pictures come first. Two are of the same day.
    others = []
    for n, day in enumerate(extras):
        taken = datetime(2031, 1, day, 13)
        after = sum(shot.taken_at <= taken for shot in shots)
        beside = min(shots, key=lambda shot: abs(shot.taken_at - taken)).asset_id
        others.append(
            ExtraPicture(
                f"extra-{n}", taken, "", after, beside, "period", "", False, 10 - n, "portrait"
            )
        )
    span = DateRange(shots[0].taken_at, shots[-1].taken_at)
    film = FilmContext(Path("."), "monthly_highlights", (span,), orientation=orientation)
    step = production_step(Config(effects={"level": "medium"}), film)
    cut = SettledCut(shots, longest_photo=7)
    plan = replace(step, material=GroupMaterial(photos, tuple(others))).plan(cut)
    return cut, [unit for unit in plan.units if unit.effect == STILLS]


def test_four_missing_days_lead_up_to_the_photo_nearest_the_middle():
    cut, runs = _film()
    [unit] = runs
    assert unit.chosen == ("shot-2",)
    assert unit.extra == ("extra-5", "extra-4", "extra-2", "extra-1")
    assert [row.asset_id for row in unit.pictures] == [*unit.extra, "shot-2"]
    assert [row.enters for row in unit.pictures] == [0, 2, 4, 6, 8]
    check_dates(unit, cut, 2, 3)


@pytest.mark.parametrize("days", [(1, 1, 1, 1), (1, 2, 6, 7)])
def test_no_run_in_a_day_or_a_week(days):
    assert not _film(days, (1, 2, 3, 4, 5))[1]


def test_two_other_days_are_too_few_even_with_four_pictures():
    assert not _film(extras=(2, 2, 3, 3))[1]


def test_two_weeks_are_long_enough():
    assert _film((1, 6, 12, 14), (3, 4, 5, 7))[1]
    assert not _film((1, 6, 12, 13), (3, 4, 5, 7))[1]


def test_a_day_already_shown_beats_looking_past_the_photo_or_the_next_shot():
    cut, runs = _film(extras=(31, 18, 17, 2, 6, 9, 15))
    [unit] = runs
    assert unit.extra == ("extra-3", "extra-4", "extra-5", "extra-6")
    check_dates(unit, cut, 2, 3)


def test_a_square_film_has_no_quick_stills():
    assert not _film(orientation="square")[1]


def test_the_chosen_photos_caption_only_appears_on_the_last_day(tmp_path, monkeypatch):
    _, [unit] = _film()
    plan = standalone_assembly_encoding_plan()
    settings = AssemblySettings(plan, target_resolution=(90, 160))
    params = GenerationParams([], tmp_path / "film.mp4", Config(), photo_fps=20)
    studio = Studio(params, settings, tmp_path, {})
    clip = AssemblyClip(tmp_path / "chosen.mp4", 6, asset_id=unit.key, is_photo=True)
    still = FilmStill(np.zeros((160, 90, 3), dtype=np.uint8), plan, "rgb24", "")
    # WHY: supply decoded photos without a library.
    photos = [Loaded(p.asset_id, still, PictureFaces(())) for p in unit.pictures]
    monkeypatch.setattr(GroupPictures, "load", lambda *_: photos)
    # WHY: the caption belongs to the assembly clip, before encoding.
    monkeypatch.setattr("immich_memories.generate_groups.encode_rgb_frames", lambda *_, **_kw: None)
    asked = UnitToDraw(unit, 6.6, (0.0, 1.2, 2.4, 3.6, 4.8), None)
    made = draw_group(asked, [clip], studio)
    assert made.caption_shows == pytest.approx((4.8, 6.6))
