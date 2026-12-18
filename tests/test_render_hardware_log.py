"""Each render says which encoder made the film, on which backend, and why when it fell back.

A scheduled film's pod log ended on "Render complete" with no word on whether the
GPU encoded it (#3128). The line travels as a render phase event, which the runner
relays to its own log, and the run record keeps it for `report` and `runs show`.
"""

from __future__ import annotations

import logging

import pytest

from immich_memories.processing.encoding_plan import EncodingPlan, HdrTransfer, OutputCodec
from immich_memories.processing.hardware import HWAccelBackend, HWAccelCapabilities
from immich_memories.processing.render_hardware import local_render_hardware


def _plan(encoder: str, codec: OutputCodec = OutputCodec.H264) -> EncodingPlan:
    return EncodingPlan(
        codec=codec,
        encoder=encoder,
        encoder_args=(),
        target_transfer=HdrTransfer.NONE,
        tone_map_to_sdr=False,
        pixel_format="yuv420p",
        container="mp4",
    )


def _caps(backend: HWAccelBackend, fallback_from: str = "") -> HWAccelCapabilities:
    return HWAccelCapabilities(
        backend=backend,
        supports_h264_encode=backend is not HWAccelBackend.NONE,
        fallback_from=fallback_from,
    )


def _line(
    *,
    requested: str = "vaapi",
    enabled: bool = True,
    caps: HWAccelCapabilities | None = None,
    planned: str = "h264_vaapi",
    used: str = "h264_vaapi",
    decode: HWAccelCapabilities | None = None,
) -> str:
    return local_render_hardware(
        requested=requested,
        hardware_enabled=enabled,
        capabilities=caps if caps is not None else _caps(HWAccelBackend.VAAPI),
        planned=_plan(planned),
        used=_plan(used),
        decode=decode,
    ).line()


def test_a_working_pin_names_its_encoder_and_backend():
    line = _line(decode=_caps(HWAccelBackend.VAAPI))

    assert line == "Encoded with h264_vaapi (backend vaapi, asked vaapi; decode vaapi)"


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        (
            {"caps": _caps(HWAccelBackend.NONE, "vaapi"), "planned": "libx264", "used": "libx264"},
            "Encoded with libx264 (backend software, asked vaapi; decode software): "
            "vaapi does not encode here; no other hardware does",
        ),
        (
            {"caps": _caps(HWAccelBackend.QSV, "vaapi"), "planned": "h264_qsv", "used": "h264_qsv"},
            "Encoded with h264_qsv (backend qsv, asked vaapi; decode software): "
            "vaapi does not encode here; qsv took over",
        ),
        (
            {"used": "libx264"},
            "Encoded with libx264 (backend software, asked vaapi; decode software): "
            "h264_vaapi failed during the render",
        ),
        (
            {"enabled": False, "planned": "libx264", "used": "libx264"},
            "Encoded with libx264 (backend software, asked off; decode software): "
            "hardware encoding is off",
        ),
        (
            {
                "requested": "auto",
                "caps": _caps(HWAccelBackend.NONE),
                "planned": "libx264",
                "used": "libx264",
            },
            "Encoded with libx264 (backend software, asked auto; decode software): "
            "no hardware encoder found",
        ),
    ],
    ids=["dead-pin-software", "dead-pin-other-gpu", "failed-mid-render", "off", "none-found"],
)
def test_a_software_or_substitute_encode_says_why(kwargs, expected):
    assert _line(**kwargs) == expected


def test_prores_says_it_is_always_software():
    hardware = local_render_hardware(
        requested="vaapi",
        hardware_enabled=True,
        capabilities=_caps(HWAccelBackend.VAAPI),
        planned=_plan("prores_ks", OutputCodec.PRORES),
        used=_plan("prores_ks", OutputCodec.PRORES),
        decode=None,
    )

    assert hardware.reason == "ProRes is always encoded in software"


def test_the_runner_relays_the_line_to_its_log(caplog):
    from immich_memories.automation.phase_log import log_phase_progress

    line = _line()
    event = {"phase": "render", "label": "Render", "message": line, "elapsed_seconds": 0.0}

    def read(after: int) -> list:
        return [(1, event)] if after < 1 else []

    caplog.set_level(logging.INFO, logger="immich_memories.automation.phase_log")
    with log_phase_progress(read, interval_seconds=60):
        pass

    assert [r.getMessage() for r in caplog.records] == [f"Phase Render: {line} (0s)"]


def test_the_run_record_report_and_runs_show_keep_it(tmp_path):
    from click.testing import CliRunner

    from immich_memories.cli import main
    from immich_memories.db import open_store
    from immich_memories.tracking.report_service import report_for_run
    from immich_memories.tracking.run_tracker import RunTracker
    from immich_memories.tracking.system_info import SystemInfo

    tracker = RunTracker("render-hw-run", capture_system=False)
    tracker.start_run(source="auto")
    run = tracker._require_started()
    run.system_info = SystemInfo("linux", "Linux 6", "3.12", "x86_64")
    tracker.db.record_system_info(tracker.run_id, run.system_info.to_dict())
    hardware = local_render_hardware(
        requested="vaapi",
        hardware_enabled=True,
        capabilities=_caps(HWAccelBackend.VAAPI),
        planned=_plan("h264_vaapi"),
        used=_plan("libx264"),
        decode=None,
    )

    tracker.record_render_hardware(hardware.to_dict())

    stored = tracker.db.get_run("render-hw-run")
    assert stored is not None and stored.system_info is not None
    assert stored.system_info.render_hardware == hardware.to_dict()
    from immich_memories.config.loader import Config

    report = report_for_run(open_store(Config()), Config(), "render-hw-run")
    assert report.data["system"]["render_hardware"] == {
        "encoder": "libx264",
        "backend": "software",
        "decode": "software",
        "requested": "vaapi",
        "reason": "h264_vaapi failed during the render",
    }
    shown = CliRunner().invoke(main, ["runs", "show", "render-hw-run"])
    assert shown.exit_code == 0, shown.output
    assert hardware.line() in " ".join(shown.output.split())


def test_an_old_record_without_it_still_loads():
    from immich_memories.tracking.system_info import SystemInfo

    old = SystemInfo("linux", "Linux 6", "3.12", "x86_64").to_dict()
    old.pop("render_hardware", None)

    assert SystemInfo.from_dict(old).render_hardware is None


@pytest.mark.parametrize(
    ("encoder", "reported", "expected"),
    [
        ("h264_qsv", "vaapi", "Encoded with h264_qsv (backend vaapi)"),
        ("h264_vaapi", None, "Encoded with h264_vaapi (backend vaapi)"),
        ("libx264", "vaapi", "Encoded with libx264 (backend software)"),
    ],
)
def test_a_worker_render_names_its_encoder_and_reported_backend(encoder, reported, expected):
    from immich_memories.processing.render_hardware import worker_render_hardware

    assert worker_render_hardware(_plan(encoder), reported).line() == expected
