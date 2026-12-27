"""A film ends in one short move: its picture plays on, softens and leaves together."""

from __future__ import annotations

import subprocess
import sys
from itertools import pairwise
from pathlib import Path

import pytest

from immich_memories.audio.mixer import (
    DuckingConfig,
    MixConfig,
    ducking_key_filter,
    music_mute_windows,
)
from immich_memories.config.loader import Config
from immich_memories.ending_timing import (
    BORROWED_SECONDS,
    ENDING_SECONDS,
    ending_borrow,
    fading,
    softening,
    source_seconds,
)
from immich_memories.processing.assembly_config import (
    AssemblyClip,
    AssemblySettings,
    TitleScreenSettings,
    TransitionType,
    standalone_assembly_encoding_plan,
)
from immich_memories.processing.beat_layout import lengths_on_the_beat
from immich_memories.processing.timeline_budget import plan_timeline
from immich_memories.processing.timeline_preview import film_sequence

STEPS = [step / 200 for step in range(201)]


def test_the_default_ending_is_two_and_a_half_seconds() -> None:
    assert Config().title_screens.ending_duration == ENDING_SECONDS == 2.5


def test_a_set_ending_keeps_its_value() -> None:
    config = Config(title_screens={"ending_duration": 7.0})
    assert config.title_screens.ending_duration == 7.0


def test_no_part_of_the_ending_is_a_still_blur() -> None:
    """Wherever the blur has stopped changing, the colour is still coming."""
    for before, after in pairwise(STEPS):
        moved = softening(after) - softening(before) + fading(after) - fading(before)
        assert moved > 0, f"nothing changes at {before:.0%} of the ending"
    assert (softening(0), fading(0)) == (0, 0)
    assert (softening(1), fading(1)) == (1, 1)


@pytest.mark.parametrize("duration", [2.0, ENDING_SECONDS, 7.0, 15.0])
def test_the_picture_leaves_the_clip_at_its_own_speed_and_never_goes_back(duration: float) -> None:
    shown = [source_seconds(step * duration, BORROWED_SECONDS, duration) for step in STEPS]

    assert shown[0] == 0
    assert all(after >= before for before, after in pairwise(shown))
    assert shown[-1] == pytest.approx(BORROWED_SECONDS)
    # The first frame at 30 fps is one frame of the clip further on.
    frame = 1 / 30
    first = source_seconds(frame, BORROWED_SECONDS, duration)
    assert first == pytest.approx(frame, rel=0.1)


def test_a_short_last_clip_keeps_a_second_of_its_own() -> None:
    assert [ending_borrow(seconds) for seconds in (4.0, 2.0, 1.9, 1.5, 1.4, 0.8)] == [
        1.0, 1.0, 0.5, 0.5, 0.0, 0.0,
    ]  # fmt: skip


def test_the_seconds_the_ending_gave_up_go_to_pictures() -> None:
    long, short = (
        plan_timeline(
            [], TitleScreenSettings(divider_mode="none", ending_duration=ending), 60.0, "album"
        )
        for ending in (7.0, ENDING_SECONDS)
    )
    assert short.target_duration == long.target_duration
    assert short.content_budget - long.content_budget == 4.5


def test_the_ending_starts_on_the_beat() -> None:
    titles = TitleScreenSettings(divider_mode="none", title_duration=3.5)
    period = 0.6
    settings = AssemblySettings(
        encoding_plan=standalone_assembly_encoding_plan(),
        transition=TransitionType.CUT,
        title_screens=titles,
        beat_times=tuple(index * period for index in range(60)),
        beat_period=period,
        # WHY: drawing a still again takes FFmpeg; here only its length matters.
        still_lengths=_AnyLength(),
    )
    clips = [
        AssemblyClip(Path(f"/{name}.mp4"), 4.0, asset_id=name, is_photo=True) for name in "abc"
    ]

    film = film_sequence(lengths_on_the_beat(clips, settings, 30), titles)

    assert film[-1].asset_id == "ending_screen"
    start = sum(clip.duration for clip in film[:-1])
    assert abs(start / period - round(start / period)) * period <= 1 / 30 + 1e-6


class _AnyLength:
    def can(self, clip: AssemblyClip) -> bool:
        return True

    def __call__(self, clip: AssemblyClip) -> AssemblyClip:
        return clip


def test_the_soundtrack_stays_aside_while_the_last_clips_music_runs_on() -> None:
    last = AssemblyClip(Path("/song.mp4"), 3.0, has_music=True, sound_tail=1.0)
    ending = AssemblyClip(Path("/end.mp4"), 2.5, is_title_screen=True)

    assert music_mute_windows([last, ending], ["cut"], 0.5) == [(0.0, 4.0)]


def test_the_clips_stop_ducking_the_music_when_the_ending_starts() -> None:
    with_ending = MixConfig(ducking=DuckingConfig(), ending_seconds=2.5)
    assert "st=57.5" in ducking_key_filter(with_ending, 60.0)
    assert "afade" not in ducking_key_filter(MixConfig(ducking=DuckingConfig()), 60.0)


def test_installing_fonts_needs_no_graphics_library() -> None:
    """The image installs its fonts in a build stage without libxcb, where cv2 can't load."""
    code = (
        "import sys; from immich_memories.titles.script_fonts import install_script_fonts; "
        "sys.exit('cv2' in sys.modules)"
    )
    assert subprocess.run([sys.executable, "-c", code], check=False).returncode == 0
