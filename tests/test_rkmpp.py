"""The Rockchip encoder: found by a real probe, H.264 only, fed from system memory."""

from __future__ import annotations

import pytest

from immich_memories.processing import hardware_detection
from immich_memories.processing.encoding_plan import (
    EncodingRequest,
    HdrMode,
    OutputCodec,
    resolve_encoding_plan,
)
from immich_memories.processing.hardware import (
    HWAccelBackend,
    HWAccelCapabilities,
    get_ffmpeg_encoder,
)
from immich_memories.processing.hardware_encode import apply_hardware_encode
from immich_memories.processing.rate_control import quality_args
from immich_memories.processing.render_hardware import encoder_backend

ROCKCHIP = HWAccelCapabilities(backend=HWAccelBackend.RKMPP, supports_h264_encode=True)


@pytest.mark.parametrize("works", [True, False])
def test_detection_needs_a_frame_encoded(monkeypatch, works):
    # WHY: no Rockchip chip on CI; the FFmpeg listing and the one-frame probe are the boundary.
    monkeypatch.setattr(hardware_detection.platform, "system", lambda: "Linux")
    monkeypatch.setattr(
        hardware_detection, "check_ffmpeg_encoder", lambda name: name == "h264_rkmpp"
    )
    monkeypatch.setattr(hardware_detection, "probe_ffmpeg_encode", lambda *_, **__: works)
    monkeypatch.setattr(hardware_detection, "check_ffmpeg_hwaccel", lambda *_: False)
    caps = hardware_detection._probe_hardware("rkmpp")
    assert caps.backend == (HWAccelBackend.RKMPP if works else HWAccelBackend.NONE)


def test_h264_uses_the_chip_and_h265_stays_in_software():
    assert get_ffmpeg_encoder(ROCKCHIP, codec="h264") == ("h264_rkmpp", [])
    assert get_ffmpeg_encoder(ROCKCHIP, codec="h265")[0] == "libx265"


@pytest.mark.parametrize(("crf", "qp"), [(18, "19"), (24, "24")])
def test_the_quality_dial_lands_on_the_measured_qp(crf, qp):
    assert quality_args("h264_rkmpp", crf) == ["-rc_mode", "CQP", "-qp_init", qp]


def test_the_render_log_names_the_chip():
    assert encoder_backend("h264_rkmpp") == "rkmpp"


def test_the_plan_is_sdr_h264_and_needs_no_upload():
    request = EncodingRequest(
        codec=OutputCodec.H264,
        hdr_mode=HdrMode.AUTO,
        hardware_enabled=True,
        preset="balanced",
        crf=23,
        container="mp4",
    )
    plan = resolve_encoding_plan(request, ROCKCHIP, input_has_hdr=True)
    assert (plan.encoder, plan.pixel_format, plan.tone_map_to_sdr) == (
        "h264_rkmpp",
        "yuv420p",
        True,
    )
    cmd = ["ffmpeg", "-i", "in.mp4", "-c:v", plan.encoder, "out.mp4"]
    assert apply_hardware_encode(cmd) == cmd
