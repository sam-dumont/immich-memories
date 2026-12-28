"""A video the last trim shortens still shows the moment it was kept for, in the finished film."""

from __future__ import annotations

import subprocess
from dataclasses import replace
from functools import partial
from pathlib import Path

import numpy as np
import pytest

from tests.e2e.fake_immich import FakeImmichServer
from tests.e2e.fake_library import ALL_PICTURES, Picture
from tests.integration.features import real_editor

pytestmark = [pytest.mark.integration, pytest.mark.fake_immich_only("serves its own videos")]

_DAY = "2024-03-09"
_SECONDS = 10.0
# The clip stands still but for this: a flash of one colour nothing else has, with a loud noise.
_SPLASH, _SPLASH_SECONDS = 8.0, 0.6
_MAGENTA = np.array([255, 0, 255], np.float32)
# WHY: the detector listens for a voice, and these clips have none. It hears one around the noise,
# as it does with a laugh.
_HEARS_A_LAUGH = """
from immich_memories.speech import fireredvad as _vad
from immich_memories.speech.models import SpeechRegion as _Region

_vad.FireRedSpeechDetector.available = property(lambda self: True)
_vad.FireRedSpeechDetector.detect_with_music = lambda self, audio, rate: (
    [_Region(start=7.0, end=9.8)], 0.0
)
"""


def _clip(path: Path, still: Path) -> Path:
    splash = f"between(t,{_SPLASH},{_SPLASH + _SPLASH_SECONDS})"
    subprocess.run(  # noqa: S603
        [
            *("ffmpeg", "-hide_banner", "-loglevel", "error", "-y"),
            *("-loop", "1", "-framerate", "30", "-i", str(still)),
            *("-f", "lavfi", "-i", f"anoisesrc=color=pink:amplitude=0.6:duration={_SECONDS}"),
            "-vf",
            "scale=1280:720:force_original_aspect_ratio=increase,crop=1280:720,"
            f"drawbox=color=magenta:t=fill:enable='{splash}',"
            "scale=in_range=full:out_range=tv,format=yuv420p,setsar=1",
            *("-af", f"volume='if({splash},1,0.02)':eval=frame"),
            *("-map", "0:v:0", "-map", "1:a:0", "-t", str(_SECONDS)),
            *("-c:v", "libx264", "-preset", "ultrafast", "-g", "30", "-c:a", "aac"),
            *("-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709"),
            *("-movflags", "+faststart", str(path)),
        ],
        check=True,
        timeout=120,
    )
    return path


def _videos(root: Path, count: int) -> list[Picture]:
    root.mkdir(parents=True)
    stills = [p for p in ALL_PICTURES if not p.is_video and p.width > p.height]
    return [
        replace(
            still,
            asset_id=f"splash-{n}",
            filename=f"splash-{n}.mp4",
            kind="video",
            source_id=still.asset_id,
            taken_at=f"{_DAY}T{8 + n:02}:10:00.000Z",
            source_file=str(_clip(root / f"splash-{n}.mp4", still.source)),
            width=1280,
            height=720,
            seconds=_SECONDS,
            people=(),
            faces=(),
        )
        for n, still in enumerate(stills[:: len(stills) // count][:count])
    ]


def _splashes(film: Path) -> int:
    """How many separate times the film shows the splash."""
    size, fps = (32, 18), 10
    raw = subprocess.run(  # noqa: S603
        [
            *("ffmpeg", "-v", "error", "-i", str(film), "-vf"),
            f"fps={fps},scale={size[0]}:{size[1]}",
            *("-f", "rawvideo", "-pix_fmt", "rgb24", "-"),
        ],
        check=True,
        capture_output=True,
        timeout=120,
    ).stdout
    frames = np.frombuffer(raw, np.uint8).reshape(-1, size[1], size[0], 3).astype(np.float32)
    seen = (np.abs(frames - _MAGENTA).max(axis=-1) < 70).mean(axis=(1, 2)) > 0.5
    return int(np.count_nonzero(np.diff(np.r_[False, seen].astype(int)) == 1))


def test_every_shortened_video_still_shows_its_loudest_moment(tmp_path: Path):
    videos = _videos(tmp_path / "clips", 8)
    server = FakeImmichServer.start(tmp_path / "immich", held=tuple(videos))
    try:
        home = real_editor.home_on(tmp_path / "home", server, {})
        made = real_editor.generate(
            home,
            *("--start", _DAY, "--end", _DAY, "--duration", "60", "--no-music", "--quiet"),
            runner=partial(real_editor.run, child=_HEARS_A_LAUGH + real_editor._REAL_EDITOR),
        )
    finally:
        server.close()

    played = [row for row in made.carriers if row["kind"] == "video"]
    assert len(played) >= 6
    assert min(row["seconds"] for row in played) < _SECONDS - 1, "the film shortened some"
    assert _splashes(made.film) == len(played), [
        (row["start_time"], row["end_time"]) for row in played
    ]
