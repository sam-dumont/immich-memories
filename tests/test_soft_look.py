"""A film whose cut has effects joins its shots through their own blur, and never mixes faces."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from immich_memories.analysis.dynamic.saved import DYNAMIC_PLAN_FILE, keep_dynamic_plan
from immich_memories.analysis.dynamic.step import DynamicStep
from immich_memories.api.models import AssetFace
from immich_memories.config.loader import Config
from immich_memories.config.models.render import TitleScreenConfig
from immich_memories.generate_soft_look import with_soft_look
from immich_memories.processing.assembly_config import (
    AssemblyClip,
    AssemblySettings,
    TitleScreenSettings,
    standalone_assembly_encoding_plan,
)
from immich_memories.processing.join_canvas import Canvas
from immich_memories.processing.join_policy import CUT, DIP, FADE, LONG_FADE
from immich_memories.processing.soft_focus import SoftFocus
from immich_memories.processing.soft_look import SoftLook
from immich_memories.processing.streaming_frame_blender import FrameBlender
from tests.conftest import make_clip
from tests.render_workers import with_worker

_WIDTH, _HEIGHT = 160, 96


class _Sink:
    def __init__(self) -> None:
        self.frames: list[np.ndarray] = []

    def write_frame(self, frame: np.ndarray) -> None:
        self.frames.append(frame.copy())


# --- the frames, in every layout a film is made in -----------------------------------------


def _stripes(layout: str, low: int, high: int) -> np.ndarray:
    """A frame of upright stripes between two levels of `layout`, its colour planes even."""
    lines = np.where(np.arange(_WIDTH) // 4 % 2, high, low)
    luma = np.tile(lines, (_HEIGHT, 1))
    if layout == "rgb24":
        return np.repeat(luma[:, :, None], 3, axis=2).astype(np.uint8)
    deep = layout != "yuv420p"
    colour = np.full(_WIDTH * _HEIGHT // 2, 512 if deep else 128)
    flat = np.concatenate([luma.ravel(), colour])
    if layout == "p010":
        return (flat << 6).astype(np.uint16)
    return flat.astype(np.uint16 if deep else np.uint8)


_LAYOUTS = {"rgb24": 1, "yuv420p": 1, "yuv420p10": 4, "p010": 4}


def _luma(frame: np.ndarray, layout: str) -> np.ndarray:
    """The frame's brightness in eight bits."""
    if layout == "rgb24":
        return frame[:, :, 0].astype(float)
    luma = frame[: _WIDTH * _HEIGHT].reshape(_HEIGHT, _WIDTH).astype(float)
    return luma / {"yuv420p": 1, "yuv420p10": 4, "p010": 256}[layout]


@pytest.mark.parametrize("layout", _LAYOUTS)
def test_a_dip_goes_through_the_pictures_blur_and_no_colour(layout) -> None:
    deep = _LAYOUTS[layout]
    before, after = (
        _stripes(layout, 60 * deep, 120 * deep),
        _stripes(layout, 100 * deep, 200 * deep),
    )
    sink = _Sink()
    blender = FrameBlender(sink, _WIDTH, _HEIGHT, dip_color="blur", semi_planar=layout == "p010")

    blender.emit_dip(iter([before] * 12), 12, rising=False)
    blender.emit_dip(iter([after] * 12), 12, rising=True)

    seen = [_luma(frame, layout) for frame in sink.frames]
    contrast = [frame.std() for frame in seen]
    assert contrast[0] > 0.8 * _luma(before, layout).std()
    assert contrast[11] < 0.2 * contrast[0]  # only its colours are left
    assert abs(seen[12].mean() - seen[11].mean()) < 5  # the next one starts from that blur
    assert np.array_equal(sink.frames[-1], after)
    assert all(89 < frame.mean() < 151 for frame in seen)
    if layout != "rgb24":  # and no tint on the way
        chroma = np.concatenate([frame[_WIDTH * _HEIGHT :] for frame in sink.frames])
        assert np.ptp(chroma) <= (64 if layout == "p010" else 1)


def test_a_dip_to_a_colour_still_ends_on_it() -> None:
    sink = _Sink()
    FrameBlender(sink, _WIDTH, _HEIGHT, dip_color="white").emit_dip(
        iter([_stripes("rgb24", 60, 120)] * 6), 6, rising=False
    )
    assert (sink.frames[-1] == 255).all()


def test_the_way_out_of_focus_has_no_jump() -> None:
    frame, out = _stripes("rgb24", 60, 120), np.empty((_HEIGHT, _WIDTH, 3), np.uint8)
    focus = SoftFocus(Canvas(_WIDTH, _HEIGHT, 30.0))
    contrast = []
    for step in range(41):
        focus.soften(frame, step / 40, out)
        contrast.append(out.std())
    assert contrast[0] == frame.std()
    assert max(a - b for a, b in zip(contrast, contrast[1:], strict=False)) < 0.35 * contrast[0]


def test_a_straight_fade_cuts_in_the_middle_of_its_time() -> None:
    sink = _Sink()
    one, two = np.full((4, 4, 3), 50, np.uint8), np.full((4, 4, 3), 200, np.uint8)
    blender = FrameBlender(sink, 4, 4)

    blender.emit_crossfade(iter([one] * 12), iter([two] * 12), 12, straight=True)

    assert [int(frame[0, 0, 0]) for frame in sink.frames] == [50] * 6 + [200] * 6


# --- which joins ---------------------------------------------------------------------------


def _shot(name: str, **fields) -> AssemblyClip:
    return AssemblyClip(Path(f"/c/{name}.mp4"), 3.0, asset_id=name, **fields)


def test_only_a_fade_between_two_faces_is_straight() -> None:
    clips = [_shot("face-1"), _shot("face-2"), _shot("hill"), _shot("face-3"), _shot("face-4")]
    look = SoftLook(frozenset({"hill"}))

    assert look.straight_fades(clips, [FADE, FADE, LONG_FADE, LONG_FADE]) == {0, 3}
    assert look.straight_fades(clips, [CUT, FADE, FADE, DIP]) == frozenset()


def test_a_card_shows_no_face_and_a_shared_screen_shows_its_shots_faces() -> None:
    card = _shot("card", is_title_screen=True)
    empty = _shot("pair", cells=(_shot("hill"), _shot("lake")))
    peopled = _shot("pair", cells=(_shot("hill"), _shot("face")))
    look = SoftLook(frozenset({"hill", "lake"}))

    assert [look.may_show_a_face(clip) for clip in (card, empty, peopled)] == [False, False, True]


# --- which films ---------------------------------------------------------------------------


class _Client:
    """An Immich that found a face on one asset, none on another, and fails on the rest."""

    def get_asset_faces(self, asset_id: str) -> list[AssetFace]:
        if asset_id == "face":
            return [AssetFace(id="f", boundingBoxX1=1, boundingBoxY1=1, boundingBoxX2=9,
                              boundingBoxY2=9, imageWidth=90, imageHeight=90)]  # fmt: skip
        if asset_id == "hill":
            return []
        raise ConnectionError("Immich is away")


@pytest.fixture
def film(tmp_path):
    """A cut made with effects on, and the settings its render starts from."""
    from immich_memories.generate import GenerationParams

    keep_dynamic_plan(lambda: DynamicStep(7, ()), lambda: _no_shots(), tmp_path)
    assert (tmp_path / DYNAMIC_PLAN_FILE).exists()
    params = GenerationParams(
        clips=[make_clip(name) for name in ("face", "hill", "unread")],
        output_path=tmp_path / "film.mp4",
        config=Config(effects={"level": "auto"}),
        client=_Client(),
        editorial_attempt_dir=tmp_path,
    )
    return params, AssemblySettings(
        encoding_plan=standalone_assembly_encoding_plan(), title_screens=TitleScreenSettings()
    )


def _no_shots():
    from immich_memories.analysis.dynamic.cut import SettledCut

    return SettledCut((), 5.0)


def _look(params, settings) -> tuple[SoftLook | None, str]:
    with_soft_look(params, settings)
    return settings.soft_look, settings.title_screens.fade_color


def test_a_cut_with_effects_blurs_and_only_a_shot_known_to_be_faceless_is(film) -> None:
    assert _look(*film) == (SoftLook(frozenset({"hill"})), "blur")


def test_without_an_immich_every_shot_may_show_a_face(film) -> None:
    params, settings = film
    assert _look(replace(params, client=None), settings) == (SoftLook(), "blur")


@pytest.mark.parametrize("colour", ["white", "black"])
def test_a_colour_that_was_asked_for_stays(film, colour) -> None:
    params, settings = film
    params.config.title_screens.fade_color = settings.title_screens.fade_color = colour
    look, fade = _look(params, settings)
    assert (look is not None, fade) == (True, colour)


def _effects_off(params) -> None:
    params.config.effects.level = "off"


def _on_an_older_worker(params) -> None:
    with_worker(params.config)


def _cut_before_plans(params) -> None:
    (params.editorial_attempt_dir / DYNAMIC_PLAN_FILE).unlink()


def _broken_plan(params) -> None:
    (params.editorial_attempt_dir / DYNAMIC_PLAN_FILE).write_text(json.dumps({"units": 3}))


@pytest.mark.parametrize(
    "change", [_effects_off, _on_an_older_worker, _cut_before_plans, _broken_plan]
)
def test_any_other_film_renders_as_it_always_did(film, change) -> None:
    params, settings = film
    change(params)
    assert _look(params, settings) == (None, "white")


def test_blur_is_white_wherever_it_cannot_be_drawn() -> None:
    assert TitleScreenConfig().fade_color == "blur"
    assert TitleScreenConfig().plain_fade_color == "white"
    assert TitleScreenConfig(fade_color="black").plain_fade_color == "black"


@pytest.mark.parametrize(
    ("level", "planned_motion", "enabled", "moving"),
    [
        ("auto", False, True, False),
        ("auto", True, True, True),
        ("auto", True, False, False),
        ("light", False, True, True),
        ("medium", False, True, True),
        ("heavy", False, True, True),
        ("heavy", True, False, False),
    ],
)
def test_a_still_title_keeps_the_other_effects_and_the_map_setting(
    film, level, planned_motion, enabled, moving
):
    from immich_memories.analysis.dynamic.units import DynamicPlan
    from immich_memories.generate_film_effects import FilmEffects

    params, settings = film
    params.config.effects.level = level
    settings.title_screens.animated_background = enabled
    plan = DynamicPlan((), 7, 0.5, animated_title_background=planned_motion)
    with_soft_look(replace(params, film_effects=FilmEffects(plan=plan)), settings)

    assert settings.soft_look is not None
    assert settings.title_screens.animated_background is enabled
    assert settings.title_screens.cpu_title_motion is moving
    assert settings.title_screens.fade_color == ("blur" if moving else "white")
