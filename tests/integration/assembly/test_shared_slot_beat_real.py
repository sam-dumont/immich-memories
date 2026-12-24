"""A shared slot (#2468) lands its way out on the music's beat, drawn again whole.

The run's own redraw is used: the photos are read from where preparation left them, and the
film's frames say when the slot leaves and what each cell shows until then.
"""

from __future__ import annotations

import subprocess
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from immich_memories.api.models import AssetType, VideoClipInfo
from immich_memories.config.loader import Config
from immich_memories.generate import GenerationParams
from immich_memories.generate_beat_redraws import BeatSlots, BeatStills
from immich_memories.generate_photos import render_photo_as_clip
from immich_memories.processing import slot_timing
from immich_memories.processing.assembly_config import (
    AssemblyClip,
    AssemblySettings,
    TransitionType,
    standalone_assembly_encoding_plan,
)
from immich_memories.processing.assembly_engine import AssemblyEngine
from immich_memories.processing.beat_cuts import join_frames
from immich_memories.processing.clip_encoder import ClipEncoder
from immich_memories.processing.ffmpeg_prober import FFmpegProber
from immich_memories.processing.output_canvas import OutputCanvas
from immich_memories.processing.probe_cache import ProbeCache
from immich_memories.processing.shared_slot_renderer import compose_shared_slots
from immich_memories.processing.shot_layout import SharedSlot, ShotLayout, cell_boxes
from immich_memories.processing.title_inserter import TitleInserter
from tests.conftest import make_asset
from tests.integration.conftest import requires_ffmpeg

pytestmark = [pytest.mark.integration, requires_ffmpeg]

CANVAS, FPS, FADE = (640, 360), 30, 15
PERIOD = 0.5
BEATS = tuple(0.21 + n * PERIOD for n in range(60))
COLOURS = {"before": (90, 90, 90), "a": (200, 0, 0), "b": (0, 0, 200), "after": (90, 90, 90)}


def _photo(folder: Path, name: str) -> VideoClipInfo:
    from PIL import Image

    folder.mkdir(exist_ok=True)
    # A dark grid over one colour, so the photo's own move changes every frame.
    x, y = np.meshgrid(np.arange(900), np.arange(1200))
    pixels = np.full((1200, 900, 3), COLOURS[name], np.uint8)
    pixels[((x // 6) % 10 == 0) | ((y // 6) % 10 == 0)] = 20
    asset = make_asset(name).model_copy(
        update={"type": AssetType.IMAGE, "original_file_name": f"{name}.png"}
    )
    Image.fromarray(pixels).save(folder / f"{name}.png")
    return VideoClipInfo(asset=asset, width=900, height=1200, duration_seconds=0)


def _moving(path: Path, seconds: float) -> Path:
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", f"testsrc2=s=180x320:r={FPS}:d={seconds}",
            "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}",
            "-c:v", "libx264", "-qp", "10", "-pix_fmt", "yuv420p", "-c:a", "aac", str(path),
        ],
        check=True, capture_output=True,
    )  # fmt: skip
    return path


def _film(tmp_path: Path, monkeypatch, *, video: bool, beats=BEATS):
    """The assembled film's frames and the clips it played."""
    monkeypatch.setattr(slot_timing, "SLOT_ENTRANCE", "slide")
    hold = 2.6
    infos = [_photo(tmp_path / "photos", name) for name in COLOURS]
    layout = ShotLayout(CANVAS, (SharedSlot.of((("a", hold, False), ("b", hold, video))),))
    params = GenerationParams(
        clips=infos,
        output_path=tmp_path / "film.mp4",
        config=Config(),
        shot_layout=layout,
        output_canvas=OutputCanvas(*CANVAS, "landscape"),
        photo_fps=FPS,
        transition_duration=0.5,
    )
    clips = [
        render_photo_as_clip(
            info,
            params,
            tmp_path,
            source_path=tmp_path / "photos" / f"{info.asset.id}.png",
            duration_seconds=hold,
        )
        for info in infos
    ]
    if video:
        clips[2] = AssemblyClip(
            _moving(tmp_path / "b.mp4", hold + 0.15), hold, asset_id="b", tail_reach=0.15
        )
    settings = AssemblySettings(
        encoding_plan=standalone_assembly_encoding_plan(16),
        transition=TransitionType.CROSSFADE,
        transition_duration=0.5,
        auto_resolution=False,
        target_resolution=CANVAS,
        normalize_clip_audio=False,
        beat_times=beats,
        beat_period=PERIOD if beats else 0.0,
    )
    prober = FFmpegProber(settings, probe_cache=ProbeCache())
    composed = compose_shared_slots(clips, layout, CANVAS, FPS, settings, prober, tmp_path)
    stills = BeatStills(params, composed, tmp_path, settings)
    settings.still_lengths, settings.slot_lengths = stills, BeatSlots(stills)
    played: list[AssemblyClip] = []
    engine = AssemblyEngine(settings, prober, ClipEncoder(settings, prober))

    def assemble(final, output, progress=None):
        played.extend(final)
        return engine.assemble_scalable(final, output, progress)

    film = TitleInserter(settings, prober).assemble_with_titles(
        composed, tmp_path / "film.mp4", assemble
    )
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(film), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        check=True, capture_output=True,
    ).stdout  # fmt: skip
    frames = np.frombuffer(raw, np.uint8).reshape(-1, CANVAS[1], CANVAS[0], 3).astype(int)
    return frames, composed, played


def _joins(clips) -> list[float]:
    lengths = [int(clip.duration * FPS) for clip in clips]
    return join_frames(lengths, ["fade"] * (len(clips) - 1), FADE)


def _off(joins) -> list[float]:
    return [min(abs(join - beat * FPS) for beat in BEATS) for join in joins]


def test_a_slot_of_photos_leaves_on_the_beat_with_every_photo_moving_to_its_end(
    tmp_path, monkeypatch
):
    frames, composed, played = _film(tmp_path, monkeypatch, video=False)

    assert max(_off(_joins(composed))) > 1
    assert max(_off(_joins(played))) <= 1
    slot, made = played[1], composed[1]
    assert int(slot.duration * FPS) != int(made.duration * FPS)
    assert [cell.asset_id for cell in slot.cells] == ["a", "b"]

    start = int(played[0].duration * FPS) - FADE
    # The film's own length says the slot plays all of its new time.
    assert len(frames) == sum(int(c.duration * FPS) for c in played) - 2 * FADE
    landed = [round(t * FPS) + start for t in slot.slot_timing.landed]
    # Never in place for less than one photo's own 2.6 s.
    assert landed[1] - landed[0] >= 2.6 * FPS - 1
    for box, colour in zip(cell_boxes(CANVAS, 2), (COLOURS["a"], COLOURS["b"]), strict=True):
        cell = frames[landed[0] : landed[1], box.y : box.y + box.height, box.x : box.x + box.width]
        # Each cell shows its own photo, on every frame of the hold, and it never stops.
        middle = np.median(cell, axis=(1, 2))
        assert np.abs(middle - np.array(colour)).max() < 45
        assert np.abs(np.diff(cell, axis=0)).mean(axis=(1, 2, 3)).min() > 0.03


def test_a_slot_holding_a_video_grows_only_into_the_footage_past_its_window(tmp_path, monkeypatch):
    frames, composed, played = _film(tmp_path, monkeypatch, video=True)

    slot, made = played[1], composed[1]
    grown = int(slot.duration * FPS) - int(made.duration * FPS)
    assert 0 <= grown <= 0.15 * FPS
    assert len(frames) == sum(int(c.duration * FPS) for c in played) - 2 * FADE


def test_without_music_a_slot_keeps_the_time_its_photos_need(tmp_path, monkeypatch):
    _, composed, played = _film(tmp_path, monkeypatch, video=False, beats=())

    start, end = composed[1].slot_timing.landed
    # 2.6 s for one photo, and a quarter of it for the other.
    assert end - start == pytest.approx(3.25, abs=1 / FPS)
    assert [replace(c, cells=()) for c in played] == [replace(c, cells=()) for c in composed]
