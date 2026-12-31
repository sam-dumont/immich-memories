"""The ending filters only the last clip's tail, and gets the frames a whole decode gave (#2709).

`render_last_clip` keeps half a second of the last clip but ran every frame of it
through the assembly's filters. The decoder now drops the frames before its last
1.5 s right after the timestamps are reset, before any costly filter; the
frame-rate filter still places every later frame where it did.
"""

from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from immich_memories.processing.streaming_frame_decoder import make_decoder
from tests.integration.conftest import requires_ffmpeg

pytestmark = [pytest.mark.integration, requires_ffmpeg]


def _source(path: Path, rate: int, jitter: bool, hlg: bool) -> Path:
    filters = ["setpts='PTS+(0.004*sin(N*1.7))/TB'"] if jitter else []
    if hlg:
        filters.append(
            "setparams=color_primaries=bt2020:color_trc=arib-std-b67:colorspace=bt2020nc"
        )
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", f"testsrc2=size=180x320:rate={rate}:duration=4",
            *(["-vf", ",".join(filters)] if filters else []),
            *(["-fps_mode", "vfr"] if jitter else []),
            "-c:v", "libx264", "-pix_fmt", "yuv420p10le" if hlg else "yuv420p", str(path),
        ],
        check=True, capture_output=True,
    )  # fmt: skip
    return path


@pytest.mark.parametrize(
    ("rate", "fps", "jitter", "hlg", "privacy"),
    [
        (60, 30, False, False, False),
        (30, 30, True, False, False),
        (30, 60, False, True, False),
        (25, 30, True, True, False),
        # The blur's noise is drawn frame by frame: the tail keeps the whole decode's.
        (30, 30, False, False, True),
    ],
)
def test_the_tail_is_the_whole_decodes_tail(tmp_path, rate, fps, jitter, hlg, privacy):
    source = _source(tmp_path / "last.mp4", rate, jitter, hlg)
    clip = SimpleNamespace(path=source, duration=4.0, is_title_screen=False)

    def frames(**kwargs) -> list[str]:
        decoder = make_decoder(
            clip,
            0,
            180,
            320,
            fps,
            None,
            privacy_mode=privacy,
            hdr_type="hlg" if hlg else None,
            **kwargs,
        )
        return [hashlib.sha256(frame.tobytes()).hexdigest() for frame in decoder]

    whole = frames()
    tail = frames(from_seconds=2.5)

    kept = fps // 2
    assert tail[-kept:] == whole[-kept:]
    # Every frame the trimmed decode gives is one the whole decode gave, in place.
    assert tail == whole[-len(tail) :]
    assert len(tail) <= round(1.5 * fps) + 1


def test_a_nearly_black_still_keeps_its_place_but_the_ending_has_a_picture(tmp_path):
    """The selected still plays in order and the reprise costs no extra time."""
    import numpy as np

    from immich_memories.processing.assembly_config import (
        AssemblyClip,
        AssemblySettings,
        TitleScreenSettings,
        TransitionType,
        standalone_assembly_encoding_plan,
    )
    from immich_memories.processing.video_assembler import VideoAssembler

    shots = []
    for name, colour in (("lit", "gray"), ("dim", "0x090909")):
        path = tmp_path / f"{name}.mp4"
        subprocess.run(
            ["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
             f"color={colour}:size=320x180:rate=20:duration=3", str(path)],
            check=True, timeout=30,
        )  # fmt: skip
        shots.append(AssemblyClip(path, 3.0, asset_id=name, is_photo=True))
    settings = AssemblySettings(
        encoding_plan=standalone_assembly_encoding_plan(),
        title_screens=TitleScreenSettings(
            divider_mode="none",
            title_override="Yesterday",
            fade_color="blur",
            title_duration=2.5,
            ending_duration=2.5,
        ),
        certified_content_intervals={shot.asset_id: (0.0, 3.0) for shot in shots},
        transition=TransitionType.CUT,
        auto_resolution=False,
        target_resolution=(320, 180),
        frame_rate=20,
    )
    film = VideoAssembler(settings).assemble_with_titles(shots, tmp_path / "film.mp4")
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(film), "-vf", "scale=2:2",
         "-pix_fmt", "gray", "-f", "rawvideo", "pipe:1"],
        check=True, capture_output=True, timeout=30,
    ).stdout  # fmt: skip
    levels = np.frombuffer(raw, np.uint8).reshape(-1, 4).mean(axis=1)
    # 2.5 s title, 2.5 s of the first still, 2 s of the second, 2.5 s ending.
    assert len(levels) == 190
    assert levels[80] > 100
    assert levels[110:141].max() < 20
    assert levels[-1] > 70
    assert np.abs(np.diff(levels[139:])).max() < 30
