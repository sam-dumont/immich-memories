"""A certified Live clip is decoded straight from its merged material (#3094).

No intermediate cut: the assembly's own decoder seeks to the certified start and stops
at the certified end, on whatever decoder the host's hardware detection picked, and on
the CPU when that detection or its checks fail.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from immich_memories.processing import gpu_frame_graph, hdr_utilities
from immich_memories.processing.assembly_config import AssemblyClip
from immich_memories.processing.hardware import HWAccelBackend, HWAccelCapabilities
from immich_memories.processing.hdr_utilities import get_colorspace_filter
from immich_memories.processing.probe_cache import VideoProbe
from immich_memories.processing.streaming_frame_decoder import make_decoder

MERGED = Path("editorial-merged.mp4")


def _caps(backend: HWAccelBackend) -> HWAccelCapabilities:
    return HWAccelCapabilities(
        backend=backend, supports_h264_decode=True, supports_h265_decode=True
    )


def _merged_probe() -> VideoProbe:
    # A merged Live Photo: lossless H.264, 8-bit 4:2:0, longer than the interval it plays.
    return VideoProbe(
        duration_seconds=4.6, video_duration_seconds=4.6, width=1920, height=1440,
        fps=30.0, codec="h264", bitrate=0, size_bytes=0, color_transfer="bt709",
        color_primaries="bt709", bit_depth=8, rotation=0, video_stream_index=0,
        has_video=True, has_audio=True, audio_codec="aac", audio_bitrate=0,
        average_frame_rate="30/1", nominal_frame_rate="30/1", pixel_format="yuv420p",
        display_turn=0,
    )  # fmt: skip


class _Probes:
    """The ffprobe boundary: what the probe says about the merged file."""

    def get(self, _path):
        return _merged_probe()


@pytest.fixture(autouse=True)
def zscale(monkeypatch):
    # WHY: replaces the `ffmpeg -filters` run that checks the host build for zscale.
    monkeypatch.setattr(hdr_utilities, "check_zscale_available", lambda: True)


@pytest.fixture
def checks(monkeypatch):
    """The outcome of the one-off FFmpeg checks the hardware path is gated on."""

    def answer(*, filters: bool, decode: bool) -> None:
        # WHY: replaces the FFmpeg run that checks the GPU device and its filters.
        monkeypatch.setattr(gpu_frame_graph, "gpu_filters_work", lambda _backend: filters)
        # WHY: replaces the FFmpeg runs that compare the hardware decode with the software one.
        monkeypatch.setattr(gpu_frame_graph, "hardware_decode_matches", lambda *_a: decode)

    return answer


def _command(capabilities: HWAccelCapabilities | None) -> list[str]:
    clip = AssemblyClip(path=MERGED, duration=1.5, asset_id="still-a", input_seek=0.25)
    ctx = SimpleNamespace(
        hdr_type="sdr",
        pix_fmt="yuv420p",
        clip_hdr_types=[None],
        clip_primaries=["bt709"],
        colorspace_filter=get_colorspace_filter("sdr"),
        decode_capabilities=capabilities,
    )
    decoder = make_decoder(
        clip, 0, 1920, 1080, 30, ctx, scale_mode="blur", probe_cache=_Probes(), planar_sdr=True
    )
    return decoder._command()


def _input_options(command: list[str]) -> list[str]:
    return command[: command.index("-i")]


def _window(command: list[str]) -> tuple[str, str]:
    head = _input_options(command)
    return head[head.index("-ss") + 1], head[head.index("-t") + 1]


@pytest.mark.parametrize(
    ("backend", "device"),
    [(HWAccelBackend.NVIDIA, "cuda"), (HWAccelBackend.APPLE, "videotoolbox")],
)
def test_the_window_decodes_on_the_gpu_graph(checks, backend, device):
    checks(filters=True, decode=True)

    command = _command(_caps(backend))

    head = _input_options(command)
    assert head[head.index("-hwaccel") + 1] == device
    # Frames stay in GPU memory through scaling.
    assert "-hwaccel_output_format" in head
    assert _window(command) == ("0.25", "1.5")
    assert command[command.index("-i") + 1] == str(MERGED)
    assert "libx264" not in command


@pytest.mark.parametrize(
    ("backend", "hwaccel"),
    [
        (HWAccelBackend.VAAPI, ["-hwaccel", "vaapi", "-hwaccel_device", "/dev/dri/renderD128"]),
        (HWAccelBackend.QSV, ["-hwaccel", "qsv"]),
        # The GPU filters failed their check: NVIDIA still decodes, into system memory.
        (HWAccelBackend.NVIDIA, ["-hwaccel", "cuda"]),
    ],
)
def test_the_window_decodes_on_the_hardware_decoder(checks, backend, hwaccel):
    checks(filters=backend is not HWAccelBackend.NVIDIA, decode=True)

    command = _command(_caps(backend))

    head = _input_options(command)
    assert head[head.index("-hwaccel") : head.index("-hwaccel") + len(hwaccel)] == hwaccel
    assert "-hwaccel_output_format" not in head
    assert _window(command) == ("0.25", "1.5")
    assert "libx264" not in command


@pytest.mark.parametrize(
    "capabilities",
    [None, _caps(HWAccelBackend.NONE), _caps(HWAccelBackend.VAAPI), _caps(HWAccelBackend.APPLE)],
)
def test_the_window_decodes_on_the_cpu_when_the_hardware_is_absent_or_fails_its_check(
    checks, capabilities
):
    checks(filters=False, decode=False)

    command = _command(capabilities)

    assert "-hwaccel" not in command
    assert _window(command) == ("0.25", "1.5")
    assert command[command.index("-i") + 1] == str(MERGED)
