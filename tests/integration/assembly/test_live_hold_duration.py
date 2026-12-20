"""A certified subframe hold keeps its cadence through the MP4 muxer."""

import json
import subprocess
from pathlib import Path

import pytest

from immich_memories.processing import editorial_live_render as certified
from immich_memories.processing.probe_cache import ProbeCache

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(
    "rate,source_frames,output_frames,duration",
    [("30", 59, 60, 2.0), ("60", 119, 120, 2.0), ("30000/1001", 59, 60, 2.002)],
)
@pytest.mark.parametrize("hardware_enabled", [False, True])
def test_certified_hold_keeps_all_frames_at_the_declared_cadence(
    tmp_path: Path, rate, source_frames, output_frames, duration, hardware_enabled
):
    source = tmp_path / "short.mp4"
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"testsrc2=size=160x120:rate={rate}",
            "-frames:v", str(source_frames), "-c:v", "libx264", "-pix_fmt", "yuv420p", str(source),
        ],
        check=True,
    )  # fmt: skip
    # The merge holds a certified shortfall on its last frame; one frame short here.
    hold = certified._hold_last_frame(
        source, 2.0, ProbeCache().get(source), hardware_enabled=hardware_enabled
    )
    stream = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames",
        "-show_streams", "-of", "json", str(source),
    ]))["streams"][0]  # fmt: skip
    assert float(stream["duration"]) == duration
    assert stream["avg_frame_rate"] == (rate if "/" in rate else rate + "/1")
    assert int(stream["nb_read_frames"]) == output_frames
    assert hold["target_frames"] == output_frames
    # Lossless x264 on every machine, so the film's encode is the only lossy step (#2692).
    assert hold["encoder"] == "libx264"
