"""The run's photos and shared slots drawn again at the length the beat gave them (#2473, #2468)."""

from __future__ import annotations

import subprocess
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock

import numpy as np
import pytest

from immich_memories.api.models import AssetType, VideoClipInfo
from immich_memories.config.loader import Config
from immich_memories.generate import GenerationParams
from immich_memories.generate_beat_redraws import BeatSlots, BeatStills
from immich_memories.generate_clips import extract_clips
from immich_memories.generate_photos import render_photo_as_clip
from immich_memories.processing import slot_timing
from immich_memories.processing.assembly_config import (
    AssemblyClip,
    AssemblySettings,
    TransitionType,
    standalone_assembly_encoding_plan,
)
from immich_memories.processing.beat_layout import lengths_on_the_beat
from immich_memories.processing.ffmpeg_prober import FFmpegProber
from immich_memories.processing.output_canvas import OutputCanvas
from immich_memories.processing.shared_slot_renderer import (
    compose_shared_slots,
    render_shared_slot,
)
from immich_memories.processing.shot_layout import SharedSlot, ShotLayout
from immich_memories.processing.soft_look import SoftLook
from tests.conftest import make_asset

CANVAS, FPS, HOLD = (320, 180), 30, 1.2


def _photo(folder: Path, name: str) -> VideoClipInfo:
    from PIL import Image

    folder.mkdir(exist_ok=True)
    picture = Image.new("RGB", (90, 120), (180, 40, 40))
    for top in range(0, 120, 20):
        picture.paste((240, 240, 240), (0, top, 90, top + 10))
    picture.save(folder / f"{name}.png")
    asset = make_asset(name).model_copy(
        update={"type": AssetType.IMAGE, "original_file_name": f"{name}.png"}
    )
    return VideoClipInfo(asset=asset, width=90, height=120, duration_seconds=0)


@pytest.fixture
def run(tmp_path):
    """A pair of photos on one screen, as the run first makes it, and what redraws it."""
    infos = [_photo(tmp_path / "photos", name) for name in "ab"]
    params = GenerationParams(
        clips=infos,
        output_path=tmp_path / "film.mp4",
        config=Config(),
        shot_layout=ShotLayout(CANVAS, (SharedSlot.of((n, HOLD, False) for n in "ab"),)),
        output_canvas=OutputCanvas(*CANVAS, "landscape"),
        photo_fps=FPS,
        transition_duration=0.2,
    )
    settings = AssemblySettings(
        encoding_plan=standalone_assembly_encoding_plan(28),
        auto_resolution=False,
        target_resolution=CANVAS,
        transition_duration=0.2,
    )
    cells = [
        render_photo_as_clip(
            info,
            params,
            tmp_path,
            source_path=tmp_path / "photos" / f"{info.asset.id}.png",
            duration_seconds=HOLD,
        )
        for info in infos
    ]
    slot = render_shared_slot(cells, CANVAS, FPS, settings, FFmpegProber(settings), tmp_path)
    stills = BeatStills(params, [slot], tmp_path, settings)
    return slot, stills, BeatSlots(stills)


class _Library:
    """An Immich that hands out one photo and counts how often it is asked for it."""

    def __init__(self, original: Path) -> None:
        self.original = original
        self.downloads: list[str] = []

    def download_asset(self, asset_id: str, output_path: Path, **_kwargs) -> Path:
        self.downloads.append(asset_id)
        output_path.write_bytes(self.original.read_bytes())
        return output_path

    def get_asset_faces(self, _asset_id: str) -> list:
        return []


def test_a_photo_drawn_again_on_the_beat_is_downloaded_once(tmp_path):
    info = _photo(tmp_path / "library", "a")
    library = _Library(tmp_path / "library" / "a.png")
    params = GenerationParams(
        clips=[info],
        output_path=tmp_path / "film.mp4",
        config=Config(),
        client=library,
        output_canvas=OutputCanvas(*CANVAS, "landscape"),
        photo_fps=FPS,
    )
    settings = AssemblySettings(
        encoding_plan=standalone_assembly_encoding_plan(28), target_resolution=CANVAS
    )
    coordinator = MagicMock()
    coordinator.sources_for.return_value = {}
    coordinator.worker_client.return_value = nullcontext(library)
    run = tmp_path / "run"

    [first] = extract_clips(params, None, run, download_coordinator=coordinator)
    drawn = BeatStills(params, [first], run, settings)(replace(first, duration=1.5))

    assert drawn is not None and _frames(drawn.path) == 45
    assert library.downloads == ["a"]


def _frames(path: Path) -> int:
    probe = ["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0"]
    shown = ["-show_entries", "stream=nb_read_frames", "-of", "csv=p=0", str(path)]
    return int(subprocess.check_output([*probe, *shown], text=True).strip().strip(","))


def test_a_shared_slot_is_drawn_again_whole_at_its_new_length(run):
    slot, _stills, slots = run
    assert slots.can(slot)

    drawn = slots(replace(slot, duration=2.0))

    assert drawn is not None and drawn.path != slot.path
    assert _frames(drawn.path) == 60
    assert [cell.asset_id for cell in drawn.cells] == ["a", "b"]
    # Its photos' own moves were drawn again too, for as long as the slot now lasts.
    assert all(_frames(cell.path) >= 60 for cell in drawn.cells)
    assert drawn.slot_timing.seconds == pytest.approx(2.0)
    assert drawn.slot_timing.entrance == slot.slot_timing.entrance


def _contrast(path: Path) -> list[float]:
    """How much every frame has in it: the wash alone, a blur, has next to nothing."""
    raw = subprocess.check_output(
        ["ffmpeg", "-v", "error", "-i", str(path), "-f", "rawvideo", "-pix_fmt", "gray", "-"]
    )
    return [float(frame.std()) for frame in np.frombuffer(raw, np.uint8).reshape(-1, 180, 320)]


@pytest.mark.parametrize("effects", [True, False])
@pytest.mark.parametrize("transition", ["cut", "crossfade"])
def test_with_effects_a_shared_screen_opens_and_ends_on_its_pictures(
    run, monkeypatch, effects, transition
):
    """The join brings the pictures on. Without effects they come up out of their own blur."""
    monkeypatch.setattr(slot_timing, "SLOT_ENTRANCE", "slide")
    slot, stills, _slots = run
    settings = replace(
        stills.settings, transition=transition, soft_look=SoftLook() if effects else None
    )
    before, after = (
        replace(slot, asset_id=name, cells=(), slot_timing=None) for name in ("before", "after")
    )
    layout = ShotLayout(CANVAS, (SharedSlot.of((n, HOLD, False) for n in "ab"),))

    made = compose_shared_slots(
        [before, *slot.cells, after],
        layout,
        CANVAS,
        FPS,
        settings,
        FFmpegProber(settings),
        slot.path.parent,
    )[1]
    stills = BeatStills(stills.params, [made], slot.path.parent, settings)
    drawn = BeatSlots(stills)(replace(made, duration=made.duration + 0.4))

    assert drawn is not None
    for shared in (made, drawn):
        seen = _contrast(shared.path)
        middle = seen[len(seen) // 2]
        assert (min(seen[:3]) > 0.9 * middle) is effects
        assert effects is False or min(seen) > 0.9 * middle


def test_a_slot_whose_photo_is_gone_from_the_run_keeps_its_length(run):
    slot, _stills, slots = run
    stranger = replace(slot.cells[1], asset_id="gone")
    lost = replace(slot, cells=(slot.cells[0], stranger))

    assert not slots.can(lost)
    assert slots(replace(lost, duration=2.0)) is None
    assert not slots.can(replace(slot, slot_timing=None))
    assert slots(replace(slot, slot_timing=None)) is None


def test_a_slot_that_cannot_be_put_together_again_keeps_the_one_it_has(run, tmp_path):
    slot, _stills, slots = run
    missing = AssemblyClip(tmp_path / "missing.mp4", 1.0, asset_id="v", tail_reach=0.15)
    broken = replace(slot, cells=(slot.cells[0], missing))

    assert slots(replace(broken, duration=2.0)) is None


def test_the_beat_pass_hands_each_shot_to_what_draws_it(run):
    slot, stills, slots = run
    settings = replace(
        stills.settings,
        beat_times=tuple(0.1 + n * 0.5 for n in range(20)),
        beat_period=0.5,
        transition=TransitionType.CUT,
        still_lengths=stills,
        slot_lengths=slots,
    )
    after = AssemblyClip(slot.path, 1.2, asset_id="after")

    timed = lengths_on_the_beat([slot, after], settings, FPS)

    # 1.5 s to 1.6 s: the slot's cut is on the beat, its file as long as it plays.
    assert int(timed[0].duration * FPS) == 48
    assert _frames(timed[0].path) == 48
    assert timed[1] is after


def test_a_photo_that_cannot_be_drawn_again_is_left_as_it_was(run, tmp_path):
    slot, stills, slots = run
    (tmp_path / "photos" / "a.png").write_bytes(b"not a picture")

    assert stills(slot.cells[0]) is None
    assert stills(replace(slot.cells[0], asset_id="gone")) is None
