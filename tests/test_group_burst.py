"""A handheld burst steadies the background and keeps the motion in front of it."""

import cv2
import numpy as np
import pytest

from immich_memories import generate_groups
from immich_memories.analysis.dynamic.group_times import SHOWN
from immich_memories.analysis.dynamic.units import GROUP, Picture, Unit
from immich_memories.analysis.facts.framing_target import PictureFaces
from immich_memories.analysis.facts.subject_framing import FaceBox
from immich_memories.config.loader import Config
from immich_memories.generate import GenerationParams
from immich_memories.generate_dynamic import Studio, UnitToDraw
from immich_memories.generate_groups import GroupPictures, Loaded, draw_group
from immich_memories.photos.photo_pipeline import FilmStill
from immich_memories.processing import group_burst
from immich_memories.processing.assembly_config import (
    AssemblySettings,
    standalone_assembly_encoding_plan,
)
from immich_memories.processing.group_grids import BURST


def _handheld():
    grain = np.random.default_rng(42).integers(48, 192, (192, 256), dtype=np.uint8)
    background = cv2.cvtColor(grain, cv2.COLOR_GRAY2RGB)
    background[48:60, 90:102] = (0, 255, 0)
    pictures = []
    # The drawer loads the chosen photo first and shows it last.
    for left, dx, dy in [(155, 0, 0), (65, -10, 6), (95, 4, -4), (125, 7, 3)]:
        image = background.copy()
        image[120:136, left : left + 16] = (255, 0, 0)
        pictures.append(np.roll(image, (dy, dx), axis=(0, 1)))
    return pictures


@pytest.fixture
def draw(tmp_path, monkeypatch):
    plan = standalone_assembly_encoding_plan()
    settings = AssemblySettings(plan, target_resolution=(256, 192))
    params = GenerationParams([], tmp_path / "film.mp4", Config(), photo_fps=10)
    studio = Studio(params, settings, tmp_path, {})
    rows = (Picture("chosen", options={SHOWN: True}), *(Picture(str(i), "extra") for i in range(3)))
    unit = Unit(GROUP, rows, BURST, options={"seed": 2})
    asked = UnitToDraw(unit, 0.4, (None,) * 4, None)

    def frames(pictures, face=None):
        loaded = [
            Loaded(
                row.asset_id,
                FilmStill(image, plan, "rgb24", ""),
                PictureFaces((face,) if face and n == 1 else ()),
            )
            for n, (row, image) in enumerate(zip(rows, pictures, strict=True))
        ]
        drawn = []
        # WHY: supply the decoded pictures in memory, without a library.
        monkeypatch.setattr(GroupPictures, "load", lambda *_: loaded)
        # WHY: inspect the drawn pixels before the encoder changes them.
        monkeypatch.setattr(
            generate_groups, "encode_rgb_frames", lambda read, *_, **_kw: drawn.extend(read())
        )
        draw_group(asked, [], studio)
        return drawn

    return frames


def test_the_background_stays_put_while_the_square_moves(draw):
    frames = draw(_handheld())
    fixed = [np.argwhere(frame[:, :, 1] > 220).mean(axis=0) for frame in frames]
    assert np.ptp(fixed, axis=0).max() <= 2
    moving = [np.argwhere(frame[:, :, 0] > 220)[:, 1].mean() for frame in frames]
    assert np.all(np.diff(moving) > 25)


def test_unlike_views_keep_the_plain_burst(draw):
    views = np.random.default_rng(12).integers(0, 256, (4, 192, 256, 3), dtype=np.uint8)
    assert group_burst.steadied(views) is None
    np.testing.assert_array_equal(draw(views), np.roll(views, -1, axis=0))


def test_a_shift_that_would_cut_a_face_keeps_the_whole_burst_plain(draw):
    views = _handheld()
    face = FaceBox(0.9, 0.4, 0.99, 0.6, named=False)
    np.testing.assert_array_equal(draw(views, face), views[1:] + views[:1])


def test_the_same_pictures_give_the_same_shifts():
    pictures = _handheld()
    shifts = group_burst.steadied(pictures)
    assert shifts is not None
    assert shifts == group_burst.steadied(pictures)
    assert shifts[0] == (0, 0)
    assert shifts[1] == pytest.approx((-10 / 256, 6 / 192), abs=0.003)


@pytest.mark.parametrize("axis", [0, 1])
def test_more_than_eight_percent_of_either_side_is_too_far(axis):
    pictures = _handheld()
    pictures[-1] = np.roll(pictures[0], 24, axis=axis)
    assert group_burst.steadied(pictures) is None
