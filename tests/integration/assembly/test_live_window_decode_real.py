"""The assembly decodes a certified Live interval straight from its merged material (#3094).

The certified cut used to be a lossless x264 encode of the interval, decoded again by the
assembly. The assembly now seeks into the merged file and stops at the interval's end.
These tests merge a Live Photo whose frames carry their own number, decode its interval
both ways on the CPU and on the host's hardware decoder, and compare the frames: the
same pictures, starting and ending on the certified frames, in SDR and in HLG.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from immich_memories import generate_downloads as downloads
from immich_memories.api.models import AssetType, VideoClipInfo
from immich_memories.processing import editorial_live_render as certified
from immich_memories.processing.assembly_config import AssemblyClip
from immich_memories.processing.hardware import HWAccelBackend, detect_hardware_acceleration
from immich_memories.processing.hdr_utilities import get_colorspace_filter
from immich_memories.processing.live_material import LiveRenderMaterial, LiveSourceEntry
from immich_memories.processing.probe_cache import ProbeCache
from immich_memories.processing.streaming_frame_decoder import make_decoder
from tests.conftest import make_asset
from tests.integration.conftest import requires_ffmpeg

pytestmark = [pytest.mark.integration, requires_ffmpeg]

SIZE = (320, 240)
FPS = 30
# Three luma steps per frame number: the counter survives the merge's level conversion.
STEP = 3
INTERVAL = [0.5, 1.5]
_SDR = ["-c:v", "libx264", "-qp", "0", "-pix_fmt", "yuv420p"]
# A 10-bit HLG source, as an iPhone records it.
_HLG = [
    "-c:v", "libx265", "-x265-params", "lossless=1:log-level=error", "-pix_fmt", "yuv420p10le",
    "-color_primaries", "bt2020", "-color_trc", "arib-std-b67", "-colorspace", "bt2020nc",
]  # fmt: skip


def _companion(path: Path, *, hdr: bool) -> Path:
    """Two seconds whose every frame is a flat grey of luma STEP x its frame number."""
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", f"nullsrc=size={SIZE[0]}x{SIZE[1]}:rate={FPS}",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
            "-vf", f"format=yuv420p,geq=lum='16+{STEP}*N':cb=128:cr=128",
            "-t", "2", *(_HLG if hdr else _SDR),
            "-c:a", "aac", "-video_track_timescale", "600", str(path),
        ],
        check=True,
    )  # fmt: skip
    return path


def _clip(material: LiveRenderMaterial) -> VideoClipInfo:
    asset = make_asset(material.still_ids[0], duration=None)
    asset.type = AssetType.IMAGE
    asset.live_photo_video_id = material.video_ids[0]
    return VideoClipInfo(
        asset=asset,
        duration_seconds=material.duration_seconds,
        live_burst_still_ids=list(material.still_ids),
        live_burst_video_ids=list(material.video_ids),
        live_burst_trim_points=list(material.trim_points),
        live_burst_shutter_timestamps=list(material.shutter_timestamps),
        live_burst_material=material.as_dict(),
        editorial_live_manifest={
            "version": certified.RENDER_VERSION,
            "material": material.as_dict(),
            "selected_interval": INTERVAL,
        },
    )


def _merged(tmp_path: Path, *, hdr: bool) -> tuple[VideoClipInfo, Path]:
    material = LiveRenderMaterial((LiveSourceEntry("still-a", "video-a", 0.0, 0.0, 1.94),))
    source = _companion(tmp_path / "video-a.mov", hdr=hdr)
    clip = _clip(material)
    merged = certified.render_certified_live(
        clip, [source], tmp_path, merge=downloads._try_merge_burst, hardware_enabled=False
    )
    return clip, merged


def _previous_cut(merged: Path, out: Path) -> Path:
    """The intermediate the certified cut used to write: lossless x264 of the interval."""
    start, end = INTERVAL
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error", "-ss", str(start), "-i", str(merged),
            "-t", str(end - start), "-c:v", "libx264", "-preset", "ultrafast", "-qp", "0",
            "-c:a", "aac", "-b:a", "128k", str(out),
        ],
        check=True,
    )  # fmt: skip
    return out


def _frames(clip: AssemblyClip, *, hdr: bool, capabilities) -> np.ndarray:
    """What the assembly's own decoder hands the film for this clip."""
    target = "hlg" if hdr else "sdr"
    probes = ProbeCache()
    ctx = SimpleNamespace(
        hdr_type=target,
        pix_fmt="yuv420p10le" if hdr else "yuv420p",
        clip_hdr_types=["hlg" if hdr else None],
        clip_primaries=["bt2020" if hdr else "bt709"],
        colorspace_filter=get_colorspace_filter(target),
        decode_capabilities=capabilities,
    )
    decoder = make_decoder(
        clip, 0, *SIZE, FPS, ctx, scale_mode="black", hdr_type="hlg" if hdr else None,
        probe_cache=probes, planar_sdr=True,
    )  # fmt: skip
    frames = [np.array(frame) for frame in decoder.iter_borrowed_frames()]
    return np.stack(frames)


def _luma(frames: np.ndarray, *, hdr: bool) -> np.ndarray:
    """Each frame's mean luma on its 8-bit scale."""
    count = len(frames)
    if hdr:
        planes = frames.reshape(count, -1).view(np.uint16)[:, : SIZE[0] * SIZE[1]]
        return planes.mean(axis=1) / 4
    return frames.reshape(count, -1)[:, : SIZE[0] * SIZE[1]].mean(axis=1)


def _decoders() -> list:
    software = pytest.param(None, id="cpu")
    capabilities = detect_hardware_acceleration()
    if capabilities.backend is HWAccelBackend.NONE:
        return [software]
    return [software, pytest.param(capabilities, id=capabilities.backend.value)]


@pytest.mark.parametrize("hdr", [False, True], ids=["sdr", "hlg"])
@pytest.mark.parametrize("capabilities", _decoders())
def test_the_window_plays_the_frames_the_cut_held(tmp_path, hdr, capabilities):
    clip, merged = _merged(tmp_path, hdr=hdr)
    start, nominal = certified.certified_live_window(clip, merged, tmp_path)
    window = AssemblyClip(path=merged, duration=nominal, asset_id="still-a", input_seek=start)
    cut = AssemblyClip(
        path=_previous_cut(merged, tmp_path / "cut.mp4"), duration=nominal, asset_id="still-a"
    )

    direct = _frames(window, hdr=hdr, capabilities=capabilities)
    before = _frames(cut, hdr=hdr, capabilities=None)

    # The interval's frames, no more: the decoder stops at the certified end.
    assert len(direct) == round(nominal * FPS)
    np.testing.assert_array_equal(direct, before)
    # The first and last are the certified ones: the same frames the whole merge shows there.
    whole = AssemblyClip(path=merged, duration=2.0, asset_id="still-a")
    first = round(start * FPS)
    everything = _frames(whole, hdr=hdr, capabilities=capabilities)
    np.testing.assert_array_equal(direct, everything[first : first + len(direct)])
    # Each frame its own number: none dropped, none repeated.
    assert np.all(np.diff(_luma(direct, hdr=hdr)) > 0)
