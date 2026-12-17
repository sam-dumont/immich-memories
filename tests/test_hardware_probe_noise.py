"""A hardware probe that fails is the normal answer on most hosts, not news."""

from __future__ import annotations

import logging
import subprocess
from unittest.mock import patch

from immich_memories.processing.hardware import probe_ffmpeg_encode

RAW_STDERR = (
    "[AVHWDeviceContext @ 0x1] No VA display found for device /dev/dri/renderD128.\n"
    "Device creation failed: -22.\n"
    "Error parsing global options: Invalid argument\n"
)


def _failing_probe(encoder: str, upload: str):
    # WHY: ffmpeg is the external boundary; this host's real hardware must not decide the test.
    failed = subprocess.CompletedProcess([], 1, stdout="", stderr=RAW_STDERR)
    with patch("immich_memories.processing.hardware.subprocess.run", return_value=failed):
        return probe_ffmpeg_encode(["-c:v", encoder], upload=upload)


def test_failing_probe_stderr_stays_out_of_the_console(caplog) -> None:
    with caplog.at_level(logging.INFO, logger="immich_memories.processing.hardware"):
        assert _failing_probe("h264_vaapi", "vaapi") is False

    assert "Error parsing global options" not in caplog.text
    assert "No VA display" not in caplog.text


def test_failing_probe_stderr_is_kept_for_debugging(caplog) -> None:
    with caplog.at_level(logging.DEBUG, logger="immich_memories.processing.hardware"):
        _failing_probe("h264_vaapi", "vaapi")

    assert "Error parsing global options" in caplog.text


def test_the_same_advice_is_given_once_however_many_probes_fail(caplog) -> None:
    with caplog.at_level(logging.INFO, logger="immich_memories.processing.hardware"):
        for encoder in ("h264_vaapi", "hevc_vaapi", "h264_qsv", "hevc_qsv"):
            _failing_probe(encoder, "vaapi")

    assert caplog.text.count("libva could not open a device") == 1


def _libva_levels(*, backend: str, dri_present: bool, caplog) -> list[int]:
    from immich_memories.config.loader import Config
    from immich_memories.processing import hardware

    hardware._advice_given.clear()
    caplog.clear()
    config = Config(hardware={"backend": backend})
    # WHY: the host's real /dev/dri and config must not decide the test.
    with (
        patch("immich_memories.processing.hardware._dri_present", return_value=dri_present),
        patch("immich_memories.config.loader.get_config", return_value=config),
        caplog.at_level(logging.INFO),
    ):
        _failing_probe("h264_vaapi", "vaapi")
    return [r.levelno for r in caplog.records if "libva could not" in r.getMessage()]


def test_no_render_node_and_no_hardware_asked_for_is_an_info_line(caplog) -> None:
    assert _libva_levels(backend="auto", dri_present=False, caplog=caplog) == [logging.INFO]


def test_a_render_node_that_cannot_be_opened_stays_a_warning(caplog) -> None:
    assert _libva_levels(backend="auto", dri_present=True, caplog=caplog) == [logging.WARNING]


def test_hardware_encoding_asked_for_and_missing_is_a_warning(caplog) -> None:
    assert _libva_levels(backend="vaapi", dri_present=False, caplog=caplog) == [logging.WARNING]


# What a QSV probe prints on an Intel GPU whose libva works when the oneVPL GPU runtime
# (`libmfx-gen1.2`) is missing: MFX_ERR_NOT_FOUND, then the same device line VAAPI prints.
QSV_NO_RUNTIME_STDERR = (
    "[AVHWDeviceContext @ 0x1] Error creating a MFX session: -9.\n"
    "Device creation failed: -1313558101.\n"
    "Failed to set value 'qsv=hw' for option 'init_hw_device': Unknown error occurred\n"
)


def _qsv_probe_without_runtime(caplog) -> list[logging.LogRecord]:
    from immich_memories.processing import hardware

    hardware._advice_given.clear()
    caplog.clear()
    failed = subprocess.CompletedProcess([], 1, stdout="", stderr=QSV_NO_RUNTIME_STDERR)
    # WHY: ffmpeg is the external boundary, and the host's /dev/dri must not decide the level.
    with (
        patch("immich_memories.processing.hardware.subprocess.run", return_value=failed),
        patch("immich_memories.processing.hardware._dri_present", return_value=True),
        caplog.at_level(logging.INFO, logger="immich_memories.processing.hardware"),
    ):
        assert probe_ffmpeg_encode(["-c:v", "hevc_qsv"], upload="qsv") is False
    return [r for r in caplog.records if r.levelno >= logging.INFO]


def test_a_qsv_session_failure_names_the_missing_onevpl_runtime(caplog) -> None:
    records = _qsv_probe_without_runtime(caplog)

    text = "\n".join(r.getMessage() for r in records)
    assert "libmfx-gen1.2" in text
    assert "render group" not in text
    assert "/dev/dri" not in text


def test_a_missing_qsv_runtime_is_an_info_line_since_vaapi_covers_the_chip(caplog) -> None:
    records = _qsv_probe_without_runtime(caplog)

    assert [r.levelno for r in records] == [logging.INFO]
