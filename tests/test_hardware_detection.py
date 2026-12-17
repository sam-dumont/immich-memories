"""Tests for hardware detection — mocking subprocess to test pure logic."""

from __future__ import annotations

import logging
import os
import subprocess
from unittest.mock import MagicMock, patch

import pytest

from immich_memories.processing.hardware import (
    HWAccelBackend,
    HWAccelCapabilities,
    get_ffmpeg_encoder,
    get_ffmpeg_hwaccel_args,
    get_ffmpeg_scale_filter,
    get_opencv_backend,
)
from immich_memories.processing.hardware_detection import (
    _cached_hardware_detection,
    _detect_apple,
    _detect_apple_chip_info,
    _detect_apple_vram,
    _detect_nvidia,
    _detect_qsv,
    _detect_vaapi,
    detect_hardware_acceleration,
)

# ---------------------------------------------------------------------------
# _detect_apple_chip_info — pure logic with mocked subprocess
# ---------------------------------------------------------------------------


class TestDetectAppleChipInfo:
    def test_detects_m1(self):
        caps = HWAccelCapabilities(backend=HWAccelBackend.APPLE)
        # WHY: mock sysctl to avoid running actual system command
        mock_result = MagicMock(returncode=0, stdout="Apple M1 Pro")
        with patch(
            "immich_memories.processing.hardware_detection.subprocess.run", return_value=mock_result
        ):
            _detect_apple_chip_info(caps)
        assert caps.extra_info["chip_generation"] == "M1"
        assert caps.extra_info["chip_variant"] == "Pro"

    def test_detects_m4_max(self):
        caps = HWAccelCapabilities(backend=HWAccelBackend.APPLE)
        mock_result = MagicMock(returncode=0, stdout="Apple M4 Max")
        with patch(
            "immich_memories.processing.hardware_detection.subprocess.run", return_value=mock_result
        ):
            _detect_apple_chip_info(caps)
        assert caps.extra_info["chip_generation"] == "M4"
        assert caps.extra_info["chip_variant"] == "Max"

    def test_plain_chip_no_variant(self):
        caps = HWAccelCapabilities(backend=HWAccelBackend.APPLE)
        mock_result = MagicMock(returncode=0, stdout="Apple M2")
        with patch(
            "immich_memories.processing.hardware_detection.subprocess.run", return_value=mock_result
        ):
            _detect_apple_chip_info(caps)
        assert caps.extra_info["chip_generation"] == "M2"
        assert "chip_variant" not in caps.extra_info

    def test_sysctl_failure_is_silent(self):
        caps = HWAccelCapabilities(backend=HWAccelBackend.APPLE)
        with patch(
            "immich_memories.processing.hardware_detection.subprocess.run",
            side_effect=FileNotFoundError,
        ):
            _detect_apple_chip_info(caps)
        assert caps.extra_info == {}

    def test_timeout_is_silent(self):
        caps = HWAccelCapabilities(backend=HWAccelBackend.APPLE)
        with patch(
            "immich_memories.processing.hardware_detection.subprocess.run",
            side_effect=subprocess.TimeoutExpired("sysctl", 5),
        ):
            _detect_apple_chip_info(caps)
        assert caps.extra_info == {}


# ---------------------------------------------------------------------------
# _detect_apple_vram
# ---------------------------------------------------------------------------


class TestDetectAppleVram:
    def test_reads_memsize(self):
        caps = HWAccelCapabilities(backend=HWAccelBackend.APPLE)
        # 16 GB in bytes
        mock_result = MagicMock(returncode=0, stdout="17179869184\n")
        with patch(
            "immich_memories.processing.hardware_detection.subprocess.run", return_value=mock_result
        ):
            _detect_apple_vram(caps)
        assert caps.vram_mb == 16384

    def test_nonzero_returncode_leaves_vram_at_zero(self):
        caps = HWAccelCapabilities(backend=HWAccelBackend.APPLE)
        mock_result = MagicMock(returncode=1, stdout="")
        with patch(
            "immich_memories.processing.hardware_detection.subprocess.run", return_value=mock_result
        ):
            _detect_apple_vram(caps)
        assert caps.vram_mb == 0


class TestDetectApple:
    def test_a_mac_is_read_as_apple_silicon_without_asking_for_the_cpu_type(self):
        answers = {
            "machdep.cpu.brand_string": "Apple M2 Pro\n",
            "hw.memsize": "34359738368\n",
        }
        asked = []

        def sysctl(argv, **_kwargs):
            asked.append(argv[-1])
            return MagicMock(returncode=0, stdout=answers.get(argv[-1], ""))

        mod = "immich_memories.processing.hardware_detection"
        # WHY: the host OS, FFmpeg build and sysctl are the boundaries; the Mac is faked.
        with (
            patch(f"{mod}.platform.system", return_value="Darwin"),
            patch(f"{mod}.check_ffmpeg_hwaccel", return_value=True),
            patch(f"{mod}.check_ffmpeg_encoder", return_value=True),
            patch(f"{mod}.subprocess.run", side_effect=sysctl),
        ):
            caps = _detect_apple()

        assert caps is not None
        assert caps.device_name == "Apple M2 Pro"
        assert caps.extra_info["chip_variant"] == "Pro"
        assert caps.vram_mb == 32768
        # macOS is Apple Silicon only: no arm64 probe, no discrete-GPU lookup.
        assert "hw.optional.arm64" not in asked
        assert "SPDisplaysDataType" not in asked


# ---------------------------------------------------------------------------
# _detect_nvidia — mocked ffmpeg checks
# ---------------------------------------------------------------------------


class TestDetectNvidia:
    def test_no_cuda_returns_none(self):
        with patch(
            "immich_memories.processing.hardware_detection.check_ffmpeg_hwaccel",
            return_value=False,
        ):
            assert _detect_nvidia() is None

    def test_cuda_available_returns_capabilities(self):
        def fake_hwaccel(name):
            return name == "cuda"

        def fake_encoder(name):
            return name == "h264_nvenc"

        def fake_decoder(name):
            return name == "h264_cuvid"

        with (
            patch(
                "immich_memories.processing.hardware_detection.check_ffmpeg_hwaccel",
                side_effect=fake_hwaccel,
            ),
            patch(
                # WHY: CI has no NVIDIA GPU; this stands in for "listed AND a probe encode works"
                "immich_memories.processing.hardware_detection._encoder_works",
                side_effect=fake_encoder,
            ),
            patch(
                "immich_memories.processing.hardware_detection.check_ffmpeg_decoder",
                side_effect=fake_decoder,
            ),
            patch(
                "immich_memories.processing.hardware_detection.subprocess.run",
                side_effect=FileNotFoundError,  # nvidia-smi not found
            ),
        ):
            caps = _detect_nvidia()

        assert caps is not None
        assert caps.backend == HWAccelBackend.NVIDIA
        assert caps.cuda_available
        assert caps.supports_h264_encode
        assert caps.supports_h264_decode
        assert caps.supports_scaling

    def test_nvenc_listed_by_ffmpeg_but_no_gpu_yields_no_encoding(self):
        """Debian's ffmpeg lists cuda + h264_nvenc on every box; only a probe encode proves a GPU (#343)."""
        with (
            patch(
                "immich_memories.processing.hardware_detection.check_ffmpeg_hwaccel",
                return_value=True,
            ),
            patch(
                # WHY: models the GPU-less Docker host — encoder listed, probe encode fails
                "immich_memories.processing.hardware_detection._encoder_works",
                return_value=False,
            ),
        ):
            caps = _detect_nvidia()

        assert caps is None or not caps.has_encoding


class TestEncoderWorks:
    def test_listed_encoder_still_needs_a_successful_probe(self):
        from immich_memories.processing.hardware_detection import _encoder_works

        with (
            # WHY: what `ffmpeg -encoders` prints is build-dependent, not hardware-dependent
            patch(
                "immich_memories.processing.hardware_detection.check_ffmpeg_encoder",
                return_value=True,
            ),
            # WHY: the probe is the real device check; both outcomes must be exercised
            patch(
                "immich_memories.processing.hardware_detection.probe_ffmpeg_encode",
                side_effect=[True, False],
            ) as probe,
        ):
            assert _encoder_works("h264_nvenc") is True
            assert _encoder_works("h264_nvenc") is False
        assert probe.call_count == 2

    def test_unlisted_encoder_is_not_probed(self):
        from immich_memories.processing.hardware_detection import _encoder_works

        with (
            patch(
                "immich_memories.processing.hardware_detection.check_ffmpeg_encoder",
                return_value=False,
            ),
            patch("immich_memories.processing.hardware_detection.probe_ffmpeg_encode") as probe,
        ):
            assert _encoder_works("h264_qsv", upload="qsv") is False
        probe.assert_not_called()


class TestEncoderProbe:
    def test_software_encoder_probe_succeeds_and_absent_hardware_encoder_fails(self):
        import shutil

        from immich_memories.processing.hardware import probe_ffmpeg_encode

        if not shutil.which("ffmpeg"):
            pytest.skip("ffmpeg not installed")

        assert probe_ffmpeg_encode(["-c:v", "libx264"]) is True
        # No NVIDIA driver on this machine: the probe must fail even if ffmpeg lists the encoder.
        assert probe_ffmpeg_encode(["-c:v", "h264_nvenc"]) is False

    def test_probe_frame_is_a_yuv_source_at_a_size_every_encoder_takes(self):
        """A 64x64 RGB testsrc frame failed NVENC on a working RTX 5060 Ti (#772)."""
        from immich_memories.processing import hardware

        # WHY: the ffmpeg process boundary; what matters is the source we hand it
        with patch.object(hardware, "_run_ffmpeg_check", return_value=(True, "")) as run:
            assert hardware.probe_ffmpeg_encode(["-c:v", "h264_nvenc"]) is True

        args = run.call_args.args[0]
        source = args[args.index("-i") + 1]
        assert source.startswith("testsrc2=")
        assert "64x64" not in source


class TestNvencProbeAdvice:
    """`Device creation failed: -22` comes out of a failed NVENC probe as readily
    as a failed VAAPI one, so matching on the message alone sent NVENC users to
    /dev/dri and the render group, which is somebody else's problem (#936).
    """

    NVENC_MINUS_22 = (
        "[AVHWDeviceContext @ 0x5561] Cannot load libnvcuvid.so.1\n"
        "Device creation failed: -22.\n"
        "[vost#0:0/h264_nvenc @ 0x5561] Error while opening encoder\n"
        "Terminating thread with return code -22 (Invalid argument)\n"
    )

    def test_nvenc_failure_with_a_visible_gpu_names_the_video_capability(self, caplog):
        from immich_memories.processing import hardware

        with (
            # WHY: the ffmpeg process boundary; the probe output is what is under test
            patch.object(hardware, "_run_ffmpeg_check", return_value=(False, self.NVENC_MINUS_22)),
            # WHY: the container runtime's own marker that a card was handed to this pod
            patch.dict(os.environ, {"NVIDIA_VISIBLE_DEVICES": "all"}),
            caplog.at_level(logging.WARNING),
        ):
            assert hardware.probe_ffmpeg_encode(["-c:v", "h264_nvenc"]) is False

        warning = "\n".join(record.getMessage() for record in caplog.records)
        assert "NVIDIA_DRIVER_CAPABILITIES=compute,video,utility,graphics" in warning
        assert "/dev/dri" not in warning
        assert "render group" not in warning

    def test_vaapi_failure_still_gets_the_render_node_advice(self, caplog):
        from immich_memories.processing import hardware

        with (
            # WHY: the ffmpeg process boundary; libva prints the same -22 NVENC does
            patch.object(
                hardware, "_run_ffmpeg_check", return_value=(False, "Device creation failed: -22.")
            ),
            # WHY: a render node that exists but cannot be opened is the case worth a warning
            patch.object(hardware, "_dri_present", return_value=True),
            caplog.at_level(logging.WARNING),
        ):
            assert hardware.probe_ffmpeg_encode(["-c:v", "h264_vaapi"], upload="vaapi") is False

        warning = "\n".join(record.getMessage() for record in caplog.records)
        assert "/dev/dri" in warning
        assert "NVIDIA_DRIVER_CAPABILITIES" not in warning

    def test_nvenc_failure_with_no_card_anywhere_stays_quiet(self, caplog, monkeypatch):
        """On a GPU-less host NVENC failing is the expected answer, not a misconfiguration."""
        from immich_memories.processing import hardware

        monkeypatch.delenv("NVIDIA_VISIBLE_DEVICES", raising=False)
        with (
            patch.object(hardware, "_run_ffmpeg_check", return_value=(False, self.NVENC_MINUS_22)),
            # WHY: nvidia-smi is the second witness; a GPU-less host has no such binary
            patch.object(hardware.subprocess, "run", side_effect=FileNotFoundError),
            caplog.at_level(logging.WARNING),
        ):
            assert hardware.probe_ffmpeg_encode(["-c:v", "h264_nvenc"]) is False

        assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


# ---------------------------------------------------------------------------
# _detect_vaapi
# ---------------------------------------------------------------------------


class TestDetectVaapi:
    def test_vaapi_listed_but_probe_fails_yields_no_encoding(self):
        with (
            patch(
                "immich_memories.processing.hardware_detection.platform.system",
                return_value="Linux",
            ),
            # WHY: ffmpeg lists vaapi + h264_vaapi on Debian regardless of /dev/dri
            patch(
                "immich_memories.processing.hardware_detection.check_ffmpeg_hwaccel",
                return_value=True,
            ),
            patch(
                "immich_memories.processing.hardware_detection._encoder_works",
                return_value=False,
            ),
        ):
            caps = _detect_vaapi()

        assert caps is not None and not caps.has_encoding

    def test_non_linux_returns_none(self):
        with patch(
            "immich_memories.processing.hardware_detection.platform.system", return_value="Darwin"
        ):
            assert _detect_vaapi() is None

    def test_linux_no_vaapi_returns_none(self):
        with (
            patch(
                "immich_memories.processing.hardware_detection.platform.system",
                return_value="Linux",
            ),
            patch(
                "immich_memories.processing.hardware_detection.check_ffmpeg_hwaccel",
                return_value=False,
            ),
        ):
            assert _detect_vaapi() is None


# ---------------------------------------------------------------------------
# _detect_qsv
# ---------------------------------------------------------------------------


class TestDetectQsv:
    def test_qsv_listed_but_probe_fails_yields_no_encoding(self):
        with (
            patch(
                "immich_memories.processing.hardware_detection.check_ffmpeg_hwaccel",
                return_value=True,
            ),
            # WHY: models an Intel-less host whose ffmpeg build lists h264_qsv
            patch(
                "immich_memories.processing.hardware_detection._encoder_works",
                return_value=False,
            ),
            patch(
                "immich_memories.processing.hardware_detection.check_ffmpeg_decoder",
                return_value=False,
            ),
        ):
            caps = _detect_qsv()

        assert caps is not None and not caps.has_encoding

    def test_no_qsv_returns_none(self):
        with patch(
            "immich_memories.processing.hardware_detection.check_ffmpeg_hwaccel",
            return_value=False,
        ):
            assert _detect_qsv() is None


# ---------------------------------------------------------------------------
# detect_hardware_acceleration — integration of detectors
# ---------------------------------------------------------------------------


class TestDetectHardwareAcceleration:
    def test_no_backends_returns_none_backend(self):
        # Clear the lru_cache so we get fresh detection
        _cached_hardware_detection.forget(hits=True)
        # WHY: no backend may talk to real hardware in a unit test
        with (
            patch(
                "immich_memories.processing.hardware_detection._detect_nvidia", return_value=None
            ),
            patch("immich_memories.processing.hardware_detection._detect_apple", return_value=None),
            patch("immich_memories.processing.hardware_detection._detect_qsv", return_value=None),
            patch("immich_memories.processing.hardware_detection._detect_vaapi", return_value=None),
        ):
            caps = detect_hardware_acceleration()
        assert caps.backend == HWAccelBackend.NONE
        _cached_hardware_detection.forget(hits=True)

    def test_first_backend_with_encoding_wins(self):
        _cached_hardware_detection.forget(hits=True)
        nvidia_caps = HWAccelCapabilities(
            backend=HWAccelBackend.NVIDIA,
            supports_h264_encode=True,
        )
        with (
            patch(
                "immich_memories.processing.hardware_detection._detect_nvidia",
                return_value=nvidia_caps,
            ),
            patch("immich_memories.processing.hardware_detection._detect_apple", return_value=None),
            patch("immich_memories.processing.hardware_detection._detect_qsv", return_value=None),
            patch("immich_memories.processing.hardware_detection._detect_vaapi", return_value=None),
        ):
            caps = detect_hardware_acceleration()
        assert caps.backend == HWAccelBackend.NVIDIA
        _cached_hardware_detection.forget(hits=True)

    def test_the_chosen_backend_is_logged_with_the_one_that_did_not_encode(self, caplog):
        """On Intel both QSV and VAAPI drive the chip; the log says which won and why."""
        _cached_hardware_detection.forget(hits=True)
        qsv = HWAccelCapabilities(backend=HWAccelBackend.QSV)
        vaapi = HWAccelCapabilities(
            backend=HWAccelBackend.VAAPI, supports_h264_encode=True, supports_h265_encode=True
        )
        # WHY: a detector talks to ffmpeg, and no unit test may reach real hardware.
        with (
            patch(
                "immich_memories.processing.hardware_detection._detect_nvidia", return_value=None
            ),
            patch("immich_memories.processing.hardware_detection._detect_apple", return_value=None),
            patch("immich_memories.processing.hardware_detection._detect_qsv", return_value=qsv),
            patch(
                "immich_memories.processing.hardware_detection._detect_vaapi", return_value=vaapi
            ),
            caplog.at_level(logging.INFO, logger="immich_memories.processing.hardware_detection"),
        ):
            caps = detect_hardware_acceleration()

        assert caps.backend == HWAccelBackend.VAAPI
        chosen = [r.getMessage() for r in caplog.records if r.levelno == logging.INFO]
        assert len(chosen) == 1
        assert "VAAPI" in chosen[0]
        assert "Intel QSV" in chosen[0]
        _cached_hardware_detection.forget(hits=True)

    def test_a_named_backend_probes_that_one_and_no_other(self):
        """`hardware.backend` exists so a measurement can say which chip it ran on.

        On a box with two encode paths, first-hit-wins would quietly hand the run
        the other one, and the row would carry a number about the wrong hardware.
        """
        _cached_hardware_detection.forget(hits=True)
        apple = HWAccelCapabilities(backend=HWAccelBackend.APPLE, supports_h264_encode=True)
        # WHY: a detector talks to ffmpeg, and no unit test may reach real hardware.
        with (
            patch(
                "immich_memories.processing.hardware_detection._detect_apple", return_value=apple
            ) as apple_probe,
            patch(
                "immich_memories.processing.hardware_detection._detect_nvidia", return_value=None
            ) as nvidia_probe,
        ):
            caps = detect_hardware_acceleration("nvidia")

        assert caps.backend == HWAccelBackend.NONE, "software, rather than the other chip"
        assert nvidia_probe.called
        assert not apple_probe.called
        _cached_hardware_detection.forget(hits=True)


# ---------------------------------------------------------------------------
# hardware.py helper functions (pure logic, no subprocess)
# ---------------------------------------------------------------------------


class TestGetFfmpegHwaccelArgs:
    def test_none_backend_returns_empty(self):
        caps = HWAccelCapabilities(backend=HWAccelBackend.NONE)
        assert get_ffmpeg_hwaccel_args(caps) == []

    def test_nvidia_decode_args(self):
        caps = HWAccelCapabilities(
            backend=HWAccelBackend.NVIDIA,
            supports_h264_decode=True,
        )
        args = get_ffmpeg_hwaccel_args(caps, operation="decode", codec="h264")
        assert "-hwaccel" in args
        assert "cuda" in args

    def test_apple_decode_args(self):
        caps = HWAccelCapabilities(backend=HWAccelBackend.APPLE)
        args = get_ffmpeg_hwaccel_args(caps, operation="decode")
        assert args == ["-hwaccel", "videotoolbox"]


class TestGetFfmpegEncoder:
    @pytest.mark.parametrize("codec", ["h264", "h265"])
    @pytest.mark.parametrize(
        ("preset", "compression_level"), [("fast", "7"), ("balanced", "4"), ("quality", "1")]
    )
    def test_vaapi_preset_follows_driver_speed_quality_order(
        self, codec: str, preset: str, compression_level: str
    ) -> None:
        caps = HWAccelCapabilities(
            backend=HWAccelBackend.VAAPI,
            supports_h264_encode=True,
            supports_h265_encode=True,
        )

        encoder, args = get_ffmpeg_encoder(caps, codec=codec, preset=preset)

        assert encoder == ("h264_vaapi" if codec == "h264" else "hevc_vaapi")
        assert args == ["-compression_level", compression_level]

    def test_nvidia_h264_encoder(self):
        caps = HWAccelCapabilities(
            backend=HWAccelBackend.NVIDIA,
            supports_h264_encode=True,
        )
        encoder, args = get_ffmpeg_encoder(caps, codec="h264")
        assert encoder == "h264_nvenc"

    def test_no_hw_falls_back_to_software(self):
        caps = HWAccelCapabilities(backend=HWAccelBackend.NONE)
        encoder, args = get_ffmpeg_encoder(caps, codec="h264")
        assert encoder == "libx264"

    def test_software_h265(self):
        caps = HWAccelCapabilities(backend=HWAccelBackend.NONE)
        encoder, args = get_ffmpeg_encoder(caps, codec="h265")
        assert encoder == "libx265"

    def test_prores_uses_software_prores_encoder(self):
        caps = HWAccelCapabilities(backend=HWAccelBackend.APPLE)
        encoder, args = get_ffmpeg_encoder(caps, codec="prores")
        assert encoder == "prores_ks"
        assert args == []

    @pytest.mark.parametrize(
        ("preset", "priority_speed"),
        [
            pytest.param("fast", "1", id="fast"),
            pytest.param("balanced", "0", id="balanced"),
            pytest.param("quality", "0", id="quality"),
        ],
    )
    def test_apple_preset_controls_speed_not_image_quality(
        self,
        preset: str,
        priority_speed: str,
    ) -> None:
        caps = HWAccelCapabilities(
            backend=HWAccelBackend.APPLE,
            supports_h265_encode=True,
        )

        encoder, args = get_ffmpeg_encoder(caps, codec="h265", preset=preset)

        assert encoder == "hevc_videotoolbox"
        assert args == ["-prio_speed", priority_speed, "-allow_sw", "1"]
        assert "-q:v" not in args

    def test_unknown_codec_is_rejected_instead_of_becoming_h265(self):
        caps = HWAccelCapabilities(backend=HWAccelBackend.NONE)
        with pytest.raises(ValueError, match="Unsupported codec"):
            get_ffmpeg_encoder(caps, codec="vp9")  # type: ignore[arg-type]


class TestGetFfmpegScaleFilter:
    def test_nvidia_scale(self):
        caps = HWAccelCapabilities(backend=HWAccelBackend.NVIDIA, supports_scaling=True)
        assert get_ffmpeg_scale_filter(caps, 1920, 1080) == "scale_cuda=1920:1080"

    def test_vaapi_scale(self):
        caps = HWAccelCapabilities(backend=HWAccelBackend.VAAPI, supports_scaling=True)
        assert get_ffmpeg_scale_filter(caps, 1920, 1080) == "scale_vaapi=1920:1080"

    def test_software_scale(self):
        caps = HWAccelCapabilities(backend=HWAccelBackend.NONE)
        assert get_ffmpeg_scale_filter(caps, 1920, 1080) == "scale=1920:1080"


class TestGetOpencvBackend:
    def test_cuda_available(self):
        caps = HWAccelCapabilities(cuda_available=True, opencv_cuda=True)
        assert get_opencv_backend(caps) == "cuda"

    def test_no_cuda(self):
        caps = HWAccelCapabilities()
        assert get_opencv_backend(caps) == "cpu"


class TestHwaccelArgsForSoftwareFilters:
    """`-hwaccel cuda -hwaccel_output_format cuda` leaves decoded frames in GPU
    memory, where a CPU filter like `scale=-2:480` cannot reach them and ffmpeg
    fails outright. Callers that filter on the CPU need the decode acceleration
    without the output-format pin.
    """

    def test_nvidia_keeps_frames_in_system_memory_when_asked(self):
        caps = HWAccelCapabilities(
            backend=HWAccelBackend.NVIDIA,
            supports_h264_decode=True,
            supports_h265_decode=True,
        )

        args = get_ffmpeg_hwaccel_args(caps, operation="decode", for_software_filters=True)

        assert "-hwaccel" in args, "hardware decode should still be requested"
        assert "cuda" in args
        assert "-hwaccel_output_format" not in args

    def test_nvidia_default_still_pins_frames_on_the_gpu(self):
        caps = HWAccelCapabilities(
            backend=HWAccelBackend.NVIDIA,
            supports_h264_decode=True,
            supports_h265_decode=True,
        )

        args = get_ffmpeg_hwaccel_args(caps, operation="decode")

        assert "-hwaccel_output_format" in args

    def test_apple_is_unaffected_because_it_already_decodes_to_system_memory(self):
        caps = HWAccelCapabilities(backend=HWAccelBackend.APPLE)

        plain = get_ffmpeg_hwaccel_args(caps, operation="decode")
        for_filters = get_ffmpeg_hwaccel_args(caps, operation="decode", for_software_filters=True)

        assert plain == for_filters == ["-hwaccel", "videotoolbox"]


class TestAFailedProbeIsRetried:
    """One busy-GPU moment must not make every later job encode in software (#2687)."""

    def test_a_missed_probe_is_retried_by_the_next_job_and_a_hit_is_kept(self):
        _cached_hardware_detection.forget(hits=True)
        nvidia = HWAccelCapabilities(
            backend=HWAccelBackend.NVIDIA, supports_h264_encode=True, supports_h265_encode=True
        )
        calls: list[int] = []

        def busy_then_free():
            calls.append(1)
            return None if len(calls) == 1 else nvidia

        # WHY: a detector talks to ffmpeg and the GPU; no unit test may reach them.
        with (
            patch("immich_memories.processing.hardware_detection._detect_nvidia", busy_then_free),
            patch("immich_memories.processing.hardware_detection._detect_apple", return_value=None),
            patch("immich_memories.processing.hardware_detection._detect_qsv", return_value=None),
            patch("immich_memories.processing.hardware_detection._detect_vaapi", return_value=None),
        ):
            assert detect_hardware_acceleration().backend == HWAccelBackend.NONE
            assert detect_hardware_acceleration().backend == HWAccelBackend.NONE
            assert len(calls) == 1  # within one job the miss is not re-probed per call
            detect_hardware_acceleration(retry_missed=True)  # the next job
            assert detect_hardware_acceleration().backend == HWAccelBackend.NVIDIA
            assert detect_hardware_acceleration(retry_missed=True).backend == HWAccelBackend.NVIDIA
            assert len(calls) == 2  # a hit is kept
        _cached_hardware_detection.forget(hits=True)

    def test_an_encoder_that_failed_its_probe_is_retried_by_the_next_job(self):
        """The card answered, but one encoder could not open for a moment.

        The backend is found, so this used to count as a hit and every later job in the
        worker encoded that codec in software.
        """
        _cached_hardware_detection.forget(hits=True)
        busy = HWAccelCapabilities(
            backend=HWAccelBackend.NVIDIA, supports_h264_encode=True, supports_h265_encode=False
        )
        free = HWAccelCapabilities(
            backend=HWAccelBackend.NVIDIA, supports_h264_encode=True, supports_h265_encode=True
        )
        answers = iter([busy, free])
        calls: list[int] = []

        def probe():
            calls.append(1)
            return next(answers)

        # WHY: a detector talks to ffmpeg and the GPU; no unit test may reach them.
        with patch("immich_memories.processing.hardware_detection._detect_nvidia", probe):
            assert not detect_hardware_acceleration("nvidia").supports_h265_encode
            assert detect_hardware_acceleration("nvidia", retry_missed=True).supports_h265_encode
            assert detect_hardware_acceleration("nvidia", retry_missed=True).supports_h265_encode
        assert len(calls) == 2  # the complete answer is kept
        _cached_hardware_detection.forget(hits=True)
