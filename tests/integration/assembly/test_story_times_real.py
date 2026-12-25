"""The times a finished film is listed at are the ones its frames show.

A film with two shared screens listed its last shot seconds before it started, and the
music's beat moved joins no listing knew about. Here every photo has its own colour, so the
film's frames say when each one comes in.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from immich_memories.api.models import AssetType, VideoClipInfo
from immich_memories.config.loader import Config
from immich_memories.generate import GenerationParams
from immich_memories.generate_beat_redraws import BeatSlots, BeatStills
from immich_memories.generate_photos import render_photo_as_clip
from immich_memories.processing import slot_timing
from immich_memories.processing.assembly_config import (
    AssemblySettings,
    TitleScreenSettings,
    TransitionType,
    standalone_assembly_encoding_plan,
)
from immich_memories.processing.output_canvas import OutputCanvas
from immich_memories.processing.probe_cache import ProbeCache
from immich_memories.processing.shared_slot_renderer import compose_shared_slots
from immich_memories.processing.shot_layout import SharedSlot, ShotLayout, cell_boxes
from immich_memories.processing.timeline_budget import TimelinePlan
from immich_memories.processing.timeline_preview import preview_timeline
from immich_memories.processing.video_assembler import VideoAssembler
from tests.conftest import make_asset
from tests.integration.conftest import requires_ffmpeg

pytestmark = [pytest.mark.integration, requires_ffmpeg]

CANVAS, FPS, FADE, HOLD = (640, 360), 30, 0.5, 2.6
PERIOD = 0.5
COLOURS = {
    "a": (200, 0, 0),
    "b": (0, 0, 200),
    "c": (0, 160, 0),
    "d": (200, 200, 0),
    "e": (0, 180, 180),
    "f": (200, 0, 200),
    "g": (230, 120, 0),
}
SLOTS = (("b", "c"), ("e", "f"))


def _photo(folder: Path, name: str) -> VideoClipInfo:
    folder.mkdir(exist_ok=True)
    Image.new("RGB", (900, 1200), COLOURS[name]).save(folder / f"{name}.png")
    asset = make_asset(name).model_copy(
        update={"type": AssetType.IMAGE, "original_file_name": f"{name}.png"}
    )
    return VideoClipInfo(asset=asset, width=900, height=1200, duration_seconds=0)


def _film(tmp_path: Path, monkeypatch, beats: tuple[float, ...]):
    """The film's frames, the prepared shots, and the times its render recorded."""
    monkeypatch.setattr(slot_timing, "SLOT_ENTRANCE", "none")
    infos = [_photo(tmp_path / "photos", name) for name in COLOURS]
    slots = tuple(SharedSlot.of((name, HOLD, False) for name in pair) for pair in SLOTS)
    layout = ShotLayout(CANVAS, slots)
    params = GenerationParams(
        clips=infos,
        output_path=tmp_path / "film.mp4",
        config=Config(),
        shot_layout=layout,
        output_canvas=OutputCanvas(*CANVAS, "landscape"),
        photo_fps=FPS,
        transition_duration=FADE,
    )
    clips = [
        render_photo_as_clip(
            info,
            params,
            tmp_path,
            source_path=tmp_path / "photos" / f"{info.asset.id}.png",
            duration_seconds=HOLD,
        )
        for info in infos
    ]
    settings = AssemblySettings(
        encoding_plan=standalone_assembly_encoding_plan(16),
        transition=TransitionType.CROSSFADE,
        transition_duration=FADE,
        auto_resolution=False,
        target_resolution=CANVAS,
        normalize_clip_audio=False,
        beat_times=beats,
        beat_period=PERIOD if beats else 0.0,
    )
    assembler = VideoAssembler(settings, probe_cache=ProbeCache())
    composed = compose_shared_slots(
        clips, layout, CANVAS, FPS, settings, assembler.prober, tmp_path
    )
    stills = BeatStills(params, composed, tmp_path, settings)
    settings.still_lengths, settings.slot_lengths = stills, BeatSlots(stills)
    film = assembler.assemble_with_titles(composed, tmp_path / "film.mp4")
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(film), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        check=True, capture_output=True,
    ).stdout  # fmt: skip
    frames = np.frombuffer(raw, np.uint8).reshape(-1, CANVAS[1], CANVAS[0], 3).astype(int)
    return frames, clips, settings.shot_times


def _patch(frame: np.ndarray, name: str) -> np.ndarray:
    """The colour in the middle of where this photo sits."""
    pair = next((pair for pair in SLOTS if name in pair), None)
    if pair is None:
        x, y = CANVAS[0] // 2, CANVAS[1] // 2
    else:
        box = cell_boxes(CANVAS, 2)[pair.index(name)]
        x, y = box.x + box.width // 2, box.y + box.height // 2
    return np.median(frame[y - 4 : y + 4, x - 4 : x + 4], axis=(0, 1))


def _shows(frame: np.ndarray, name: str) -> bool:
    return bool(np.abs(_patch(frame, name) - np.array(COLOURS[name])).max() < 45)


@pytest.mark.parametrize(
    "beats", [(), tuple(0.21 + n * PERIOD for n in range(80))], ids=["no-music", "on-the-beat"]
)
def test_recorded_times_are_when_the_frames_show_each_shot(tmp_path, monkeypatch, beats):
    frames, _, times = _film(tmp_path, monkeypatch, beats)

    assert set(times) == set(COLOURS)
    for pair in SLOTS:
        assert times[pair[0]] == times[pair[1]]
    for name, (start, held) in times.items():
        first, last = round(start * FPS), round((start + held) * FPS)
        assert _shows(frames[(first + last) // 2], name), name
        if first:
            # The frame before is still the last shot's alone, and the next ones move to this.
            before = _patch(frames[first - 1], name)
            assert np.abs(_patch(frames[first - 3], name) - before).max() < 12, name
            assert np.abs(_patch(frames[first + 12], name) - before).max() > 40, name
    end = max(start + held for start, held in times.values())
    assert round(end * FPS) == len(frames)


def test_the_preview_of_a_cut_lists_the_times_its_render_plays(tmp_path, monkeypatch):
    frames, clips, times = _film(tmp_path, monkeypatch, ())

    content = len(COLOURS) * HOLD
    listed, seconds = preview_timeline(
        clips,
        TimelinePlan(content, content, 0.0, 0.0, 0.0, 0.0, 0),
        TitleScreenSettings(enabled=False, divider_mode="none"),
        "crossfade",
        FADE,
        SLOTS,
    )

    # A frame of rounding for each shot and join before it.
    room = 2 * len(COLOURS) / FPS
    for name, (start, held) in times.items():
        assert listed[name] == pytest.approx((start, held), abs=room), name
    assert seconds == pytest.approx(len(frames) / FPS, abs=room)
