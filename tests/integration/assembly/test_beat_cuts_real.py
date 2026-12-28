"""Real-FFmpeg check that a film's cuts land on its music's beat (#2473).

Three single-colour shots, so the film itself says on which frame each cut falls.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np
import pytest

from tests.integration.conftest import requires_ffmpeg

pytestmark = [pytest.mark.integration, requires_ffmpeg]

FPS = 30
SIZE = (320, 180)


def _shot(path: Path, colour: str, seconds: float = 4.0) -> Path:
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y",
         "-f", "lavfi", "-i", f"color=c={colour}:s={SIZE[0]}x{SIZE[1]}:r={FPS}:d={seconds}",
         "-f", "lavfi", "-i", f"anullsrc=r=48000:cl=stereo:d={seconds}",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(path)],
        check=True,
    )  # fmt: skip
    return path


def _cut_frames(film: Path) -> list[int]:
    """Frames where the picture's colour changes."""
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(film), "-vf", "scale=8:8,format=rgb24",
         "-f", "rawvideo", "-"],
        check=True, capture_output=True,
    ).stdout  # fmt: skip
    frames = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 8 * 8 * 3).astype(int)
    change = np.abs(np.diff(frames, axis=0)).mean(axis=1)
    return [int(i) + 1 for i in np.flatnonzero(change > 40)]


class _Redraw:
    """Draws a photo again at its new length, as the run does from its picture."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.drawn: list[float] = []

    def can(self, clip) -> bool:
        return clip.is_photo

    def __call__(self, clip):
        from dataclasses import replace

        self.drawn.append(clip.duration)
        colour = clip.path.stem
        path = _shot(self.folder / f"{colour}-{len(self.drawn)}.mp4", colour, clip.duration)
        return replace(clip, path=path)


def _film(
    tmp_path: Path,
    beats: tuple[float, ...],
    period: float,
    redraw: _Redraw | None = None,
    lengths: tuple[float, float, float] = (2.9, 2.9, 3.0),
    bars: tuple[float, ...] = (),
) -> Path:
    from immich_memories.processing.assembly_config import (
        AssemblyClip,
        AssemblySettings,
        TransitionType,
        standalone_assembly_encoding_plan,
    )
    from immich_memories.processing.assembly_engine import AssemblyEngine
    from immich_memories.processing.clip_encoder import ClipEncoder
    from immich_memories.processing.ffmpeg_prober import FFmpegProber
    from immich_memories.processing.song_cues import SongCues
    from immich_memories.processing.title_inserter import TitleInserter

    settings = AssemblySettings(
        encoding_plan=standalone_assembly_encoding_plan(28),
        transition=TransitionType.CUT,
        predecided_transitions=["cut", "cut"],
        transition_duration=0.5,
        auto_resolution=False,
        target_resolution=SIZE,
        normalize_clip_audio=False,
        beat_times=beats,
        beat_period=period,
        song_cues=SongCues(bars=bars),
        still_lengths=redraw,
    )
    prober = FFmpegProber(settings)
    engine = AssemblyEngine(settings, prober, ClipEncoder(settings, prober))
    clips = [
        # A photo, 2.9 s: its cut moves onto the beat at 3.0 s.
        AssemblyClip(
            _shot(tmp_path / "red.mp4", "red", max(4.0, lengths[0])), lengths[0], is_photo=True
        ),
        # A video with footage past its window: its cut grows onto the beat at 6.0 s.
        AssemblyClip(_shot(tmp_path / "green.mp4", "green"), lengths[1], tail_reach=0.15),
        AssemblyClip(_shot(tmp_path / "blue.mp4", "blue"), lengths[2], is_photo=True),
    ]
    # The beat sets the lengths before any title borrows from them, on every film.
    inserter = TitleInserter(settings, prober)
    return inserter.assemble_with_titles(clips, tmp_path / "film.mp4", engine.assemble_scalable)


BEATS = tuple(i * 0.5 for i in range(40))


def test_the_cuts_land_on_the_beat(tmp_path: Path) -> None:
    redraw = _Redraw(tmp_path)
    film = _film(tmp_path, BEATS, 0.5, redraw)
    assert _cut_frames(film) == [90, 180]
    # The photo that moved was drawn again at its new length, never held on a frame.
    assert redraw.drawn == [pytest.approx(3.0, abs=1 / FPS)]


def test_a_cut_takes_a_bar_line_over_a_nearer_beat(tmp_path: Path) -> None:
    redraw = _Redraw(tmp_path)
    film = _film(tmp_path, BEATS, 0.5, redraw, bars=(0.5, 2.5, 4.5, 6.5))
    # The beat at 3.0 s is nearest to the photo's cut at 2.9 s; the bar line is at 2.5 s.
    assert _cut_frames(film)[0] == 75


def test_a_photo_the_run_cannot_draw_again_keeps_its_length(tmp_path: Path) -> None:
    film = _film(tmp_path, BEATS, 0.5)
    # Only the video moves: 150 ms later, onto no beat, so it stays.
    assert _cut_frames(film) == [87, 174]


def test_without_a_beat_the_cuts_stay_where_selection_put_them(tmp_path: Path) -> None:
    film = _film(tmp_path, (), 0.0)
    assert _cut_frames(film) == [87, 174]


def _metronome(path: Path, bpm: float, first: float, seconds: float = 12.0) -> list[float]:
    """A click track whose first click is ``first`` seconds in, so the grid has a phase."""
    rate = 48_000
    rng = np.random.default_rng(3)
    mono = 0.02 * rng.standard_normal(int(seconds * rate)).astype(np.float32)
    clicks = list(np.arange(first, seconds - 0.1, 60.0 / bpm))
    for click in clicks:
        at = int(round(click * rate))
        hit = np.hanning(480) * np.sign(rng.standard_normal(480))
        mono[at : at + 480] += hit.astype(np.float32)
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "f32le", "-ar", str(rate), "-ac", "1", "-i", "-",
         "-c:a", "pcm_s16le", str(path)],
        input=mono.tobytes(), check=True,
    )  # fmt: skip
    return [float(click) for click in clicks]


def test_cuts_land_on_the_clicks_of_a_metronome_that_does_not_start_at_zero(
    tmp_path: Path,
) -> None:
    """The beat read from the music, not a given grid: its phase must be the clicks' own."""
    from immich_memories.audio.beat_grid import music_beats

    clicks = _metronome(tmp_path / "metronome.wav", 117.2, first=0.137)
    beats, period = music_beats(tmp_path / "metronome.wav")
    assert period == pytest.approx(60 / 117.2, abs=0.005)

    film = _film(tmp_path, beats, period, _Redraw(tmp_path), lengths=(2.9, 3.0, 3.0))

    cuts = [frame / FPS for frame in _cut_frames(film)]
    assert len(cuts) == 2
    for cut in cuts:
        assert min(abs(cut - click) for click in clicks) <= 1 / FPS


def test_cuts_past_the_end_of_a_chosen_song_still_land_on_its_beat(tmp_path: Path) -> None:
    """The song is 10.3 s, no whole number of beats, and both cuts come after its end."""
    from immich_memories.audio.beat_grid import music_beats
    from immich_memories.config.loader import Config
    from immich_memories.generate_music import resolve_music

    clicks = _metronome(tmp_path / "metronome.wav", 117.2, first=0.137, seconds=10.3)
    song = resolve_music(
        Config(), tmp_path / "metronome.wav", False, [], tmp_path / "run", None,
        transition_overlap=0.0, video_duration=18.4,
    ).path  # fmt: skip
    assert song is not None
    beats, period = music_beats(song)

    film = _film(tmp_path, beats, period, _Redraw(tmp_path), lengths=(12.4, 3.0, 3.0))

    cuts = [frame / FPS for frame in _cut_frames(film)]
    assert len(cuts) == 2 and cuts[0] > clicks[-1] + 1
    for cut in cuts:
        steps = (cut - clicks[0]) / (60 / 117.2)
        assert abs(steps - round(steps)) * (60 / 117.2) <= 1.5 / FPS
