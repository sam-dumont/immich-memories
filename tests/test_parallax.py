"""What moves at each depth, and which of the cut's photos get that move."""

from dataclasses import replace
from pathlib import Path

import cv2
import numpy as np
import pytest
from PIL import Image

from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.cut import CutShot, SettledCut
from immich_memories.analysis.dynamic.fit import fit_units
from immich_memories.analysis.dynamic.shot_effects import shot_effects
from immich_memories.analysis.dynamic.step import DynamicStep
from immich_memories.analysis.runtime.plan import EditorialPlan, EditorialSelection
from immich_memories.analysis.runtime.settled_cut import settled_cut
from immich_memories.analysis.runtime.smart_pipeline import ClipWithSegment
from immich_memories.analysis.runtime.source_route import EditorialSourcePlan
from immich_memories.api.models import AssetType
from immich_memories.config.loader import Config
from immich_memories.generate import GenerationParams
from immich_memories.generate_dynamic import Studio, UnitToDraw
from immich_memories.generate_parallax import draw_parallax
from immich_memories.processing.assembly_config import (
    AssemblyClip,
    AssemblySettings,
    standalone_assembly_encoding_plan,
)
from immich_memories.processing.drawn_file import CannotDraw
from immich_memories.processing.editorial_timing import (
    EditorialTimingPolicy,
    bind_editorial_timeline,
)
from immich_memories.processing.encoding_plan import HdrTransfer
from tests.conftest import make_clip
from tests.immich_fakes import fake_immich_client
from tests.integration.features.hdr_films import HLG, assert_hdr, frames_of
from tests.iphone_photo import depth_photo
from tests.test_dynamic_fit import join
from tests.test_dynamic_plan import Maker


def test_a_near_square_moves_against_the_texture_behind_it():
    from immich_memories.photos.parallax import Parallax

    # A textured far wall on the left, the middle distance behind a close square.
    texture = np.random.default_rng(42).integers(1, 255, (320, 480, 3), dtype=np.uint8)
    photo = cv2.GaussianBlur(texture, (5, 5), 1.0)
    depth = np.full((320, 480), 0.5, dtype=np.float32)
    depth[:, :160] = 0
    depth[80:240, 200:360] = 1
    photo[80:240, 200:360] = 255
    first, middle, last = Parallax(photo, depth, seed=0).frames(3, hardware=False)

    def square(frame):
        return np.where(frame[:, :, 0] > 230)[1].mean()

    def wall(frame):
        return frame[40:280, 20:140, 0].astype(np.float32)

    across, _ = cv2.phaseCorrelate(wall(first), wall(last))[0]
    assert abs(across) == pytest.approx(480 * 0.012, abs=0.5)
    assert (square(last) - square(first)) * across < -10
    assert square(middle) == pytest.approx((square(first) + square(last)) / 2, abs=0.1)


@pytest.mark.parametrize("size", [(640, 360), (360, 640)])
@pytest.mark.parametrize("seed", range(5))
def test_no_edge_repeats_or_goes_black(size, seed):
    from immich_memories.photos.parallax import Parallax

    width, height = size
    photo = np.random.default_rng(7).integers(20, 200, (height, width, 3), dtype=np.uint8)
    depth = np.zeros((height // 2, width // 2), dtype=np.float32)
    # Force the largest displacement right at all four edges.
    depth[:30] = depth[-30:] = depth[:, :30] = depth[:, -30:] = 1
    for frame in Parallax(photo, depth, seed).frames(2, hardware=False):
        assert frame.min() >= 20
        for edge in (frame, frame[::-1], frame.transpose(1, 0, 2), frame.transpose(1, 0, 2)[::-1]):
            assert not np.array_equal(edge[0], edge[2])


def _plan(shots, has_depth, *before, seed=7):
    maker = shot_effects(FilmContext(Path("."), "day", ()))
    return DynamicStep(seed, (*before, maker), may_grow=0).plan(
        SettledCut(tuple(shots), 5, has_depth=has_depth)
    )


def _photo_cut(download):
    names = ["first", "jpeg", "edited", "missing", "photo", "last"]
    clips = [make_clip(name) for name in names]
    for clip in clips:
        asset = clip.asset
        asset.type = AssetType.IMAGE
        asset.original_file_name = "ordinary.jpg" if asset.id == "jpeg" else "picture.HEIC"
        asset.is_edited = asset.id == "edited"
    carriers = [{"asset_id": name, "seconds": 3} for name in names]
    policy = EditorialTimingPolicy(18, None, "null", "cut", 0)
    timeline = policy.resolve(carriers, {clip.asset.id: clip.asset for clip in clips})
    projected = EditorialSourcePlan(
        tuple(ClipWithSegment(clip, 0, 3, 0) for clip in clips),
        EditorialPlan(tuple(EditorialSelection(name, 0, 3, "still") for name in names)),
        render_timing=bind_editorial_timeline(policy, timeline, names),
    )
    return settled_cut(carriers, projected, 3, download_original=download)


@pytest.mark.parametrize("flat", [True, False])
def test_only_a_photo_with_usable_depth_gets_the_move(flat):
    pixels = Image.new("RGB", (480, 320))
    depth = Image.new("L", pixels.size)
    if not flat:
        depth.paste(255, (110, 50, 370, 270))
    asked = []

    def download(key, target):
        asked.append(key)
        if key == "missing":
            raise OSError("Original unavailable")
        return depth_photo(target, pixels, depth)

    cut = _photo_cut(download)
    assert not asked
    step = DynamicStep(7, (shot_effects(FilmContext(Path("."), "day", ())),), may_grow=0)
    plan = step.plan(cut)
    assert step.plan(cut) == plan
    assert asked == ["missing", "photo"]
    if flat:
        assert not plan.units
    else:
        [unit] = plan.units
        assert (unit.effect, unit.key, unit.seconds) == ("parallax", "photo", 3.0)
        assert "photo" not in plan.lengths
        assert sum(
            plan.lengths.get(shot.asset_id, shot.seconds) for shot in cut.shots
        ) == pytest.approx(18)


@pytest.mark.parametrize(("gap", "expected"), [(8, ["star"]), (9, ["early", "star"])])
def test_stars_get_first_pick_and_the_moves_stay_forty_seconds_apart(gap, expected):
    shots = [
        CutShot("first", 4),
        CutShot("early", 4),
        *(CutShot(f"shot-{n}", 4) for n in range(gap)),
        CutShot("star", 4, favourite=True),
        CutShot("last", 4),
    ]
    other = Maker(join("shot-2", "shot-3"))
    plan = _plan(shots, {"early", "star"}.__contains__, other)
    assert [u.key for u in plan.units if u.effect == "parallax"] == expected


def test_the_ends_shared_shots_videos_and_neighbours_need_no_depth_read():
    slot = ("one", "two")
    shots = [
        CutShot("first", 3),
        CutShot("one", 3, slot=slot),
        CutShot("two", 3, slot=slot),
        CutShot("video", 3, moving=True),
        CutShot("before", 3),
        CutShot("a", 3),
        CutShot("b", 3),
        CutShot("after", 3),
        CutShot("last", 3),
    ]
    asked = []
    plan = _plan(shots, lambda key: not asked.append(key), Maker(join("a", "b")))
    assert not asked
    assert not any(unit.effect == "parallax" for unit in plan.units)


def test_replaying_a_changed_shot_keeps_the_new_interval_and_its_motion():
    shots = [CutShot(key, 3.0) for key in ("first", "photo", "last")]
    plan = _plan(shots, lambda _key: True)
    for changed in (CutShot("photo", 4), CutShot("photo", 3, moving=True)):
        cut = SettledCut((shots[0], changed, shots[2]), 5)
        fitted = fit_units(cut, plan.units, plan.beat_seconds)
        assert not fitted.effects
        assert fitted.sequence[1].seconds == changed.seconds


@pytest.mark.parametrize(("place", "effects"), [(2, ["parallax"]), (3, ["split", "parallax"])])
def test_a_pair_slides_only_with_a_plain_shot_between_it_and_parallax(tmp_path, place, effects):
    from tests.test_group_places import _pairs

    step, cut = _pairs(tmp_path)
    shots = (*cut.shots[:place], CutShot("photo", 4), *cut.shots[place + 1 :])
    cut = replace(cut, shots=shots, has_depth=lambda key: key == "photo")
    plan = step.plan(cut)
    assert [unit.effect for unit in plan.units] == effects
    fitted = fit_units(cut, plan.units, plan.beat_seconds)
    assert [key for row in fitted.sequence for key in row.shots] == [s.asset_id for s in shots]


@pytest.mark.parametrize(
    ("mode", "transfer"),
    [("blur", HdrTransfer.NONE), ("fit", HdrTransfer.NONE), ("blur", HdrTransfer.HLG)],
)
def test_a_wide_photo_moves_inside_its_window_in_a_tall_film(tmp_path, mode, transfer):
    clip = make_clip("photo", width=320, height=180)
    clip.asset.type = AssetType.IMAGE
    clip.asset.original_file_name = "photo.heic"
    pixels = Image.new("RGB", (320, 180), (35, 40, 100))
    pixels.paste("white", (145, 75, 175, 105))
    depth = Image.new("L", pixels.size)
    depth.paste(255, (100, 25, 220, 155))
    (tmp_path / "photos").mkdir()
    path = depth_photo(tmp_path / "photos/photo.heic", pixels, depth)
    config = Config(hardware={"enabled": False}, output={"codec": "h265"})
    params = GenerationParams([clip], tmp_path / "film.mp4", config, photo_fps=20, scale_mode=mode)
    plan = replace(standalone_assembly_encoding_plan(), target_transfer=transfer)
    studio = Studio(
        params, AssemblySettings(plan, target_resolution=(180, 320)), tmp_path / "drawings", {}
    )
    studio.directory.mkdir()
    [unit] = _plan([CutShot(key, 3) for key in ("first", "photo", "last")], lambda _key: True).units
    asked = UnitToDraw(unit, 3, (None,), None)
    source = AssemblyClip(tmp_path / "plain.mp4", 3, asset_id="photo", is_photo=True)

    made = draw_parallax(asked, [source], studio)
    frames = frames_of(made.path, size=(180, 320))
    if transfer is HdrTransfer.HLG:
        assert_hdr(made.path, HLG)
    assert len(frames) == 60
    assert (frames[0, :30, :, 0].mean() < 80) == (mode == "fit")
    assert np.abs(frames[0, 130:190] - frames[-1, 130:190]).max() > 100

    depth_photo(path, pixels, depth, representation=None)
    with pytest.raises(CannotDraw, match="depth"):
        draw_parallax(asked, [source], studio)


def test_a_photo_edited_since_the_cut_keeps_its_plain_move_without_a_download(tmp_path):
    clip = make_clip("photo", width=320, height=180)
    clip.asset.type = AssetType.IMAGE
    clip.asset.original_file_name = "photo.heic"
    clip.asset.is_edited = True
    # WHY: the saved plan can reach a worker without the original photo.
    client = fake_immich_client()
    params = GenerationParams([clip], tmp_path / "film.mp4", Config(), client=client)
    studio = Studio(
        params, AssemblySettings(standalone_assembly_encoding_plan()), tmp_path / "drawings", {}
    )
    [unit] = _plan([CutShot(key, 3) for key in ("first", "photo", "last")], lambda _key: True).units
    source = AssemblyClip(tmp_path / "plain.mp4", 3, asset_id="photo", is_photo=True)
    with pytest.raises(CannotDraw, match="depth"):
        draw_parallax(UnitToDraw(unit, 3, (None,), None), [source], studio)
    client.download_asset.assert_not_called()


def test_a_failed_device_hands_the_same_frame_to_opencv(monkeypatch):
    from immich_memories.photos import parallax
    from immich_memories.titles.gpu_work import OnTheGpu

    photo = np.random.default_rng(42).integers(1, 255, (180, 320, 3), dtype=np.uint8)
    depth = np.tile(np.linspace(0, 1, 320, dtype=np.float32), (180, 1))
    move = parallax.Parallax(photo, depth, seed=2)
    expected = list(move.frames(4, hardware=False))

    class Device:
        cuts = 0
        released = False

        def cut(self, origin, fraction):
            self.cuts += 1
            if self.cuts == 2:
                raise RuntimeError("Device lost")
            return cv2.remap(photo, origin, fraction, cv2.INTER_LINEAR)

        def release(self):
            self.released = True

    device = Device()
    # WHY: simulate a GPU that fails on the second frame of a move.
    monkeypatch.setattr(parallax, "_device", lambda _pixels: OnTheGpu(device, "Metal"))
    np.testing.assert_array_equal(list(move.frames(4, hardware=True)), expected)
    assert device.cuts == 2
    assert device.released


@pytest.mark.integration
@pytest.mark.parametrize("dtype", [np.uint8, np.uint16])
def test_quadrants_and_opencv_agree_to_one_code(dtype):
    from immich_memories.photos.parallax import Parallax
    from immich_memories.titles.gpu_work import OnTheGpu, kernels_run_here

    if not kernels_run_here():
        pytest.skip("Quadrants cannot run on this machine")
    from immich_memories.photos.parallax_kernels import GpuParallax

    rng = np.random.default_rng(19)
    photo = rng.integers(0, np.iinfo(dtype).max + 1, (271, 480, 3), dtype=dtype)
    depth = rng.random((23, 40), dtype=np.float32)
    device = OnTheGpu.put(lambda: GpuParallax(photo), "Parallax", or_processor=True)
    assert device is not None
    try:
        for seed in range(5):
            move = Parallax(photo, depth, seed)
            for i, cpu in enumerate(move.frames(5, hardware=False)):
                maps = move.maps(i / 4)
                drawn = device.call(lambda gpu, maps=maps: gpu.cut(*maps))
                assert np.abs(cpu.astype(int) - drawn).max() <= 1
    finally:
        device.close()
