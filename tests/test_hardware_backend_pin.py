"""`hardware.backend` decides the encoder everywhere, and a dead pin falls back to working hardware.

Preflight, `immich-memories hardware`, the run record and the render all read one
resolution: `detect_hardware_acceleration`, which honours the pin.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from unittest.mock import patch

import pytest
from click.testing import CliRunner

from immich_memories.config import loader as config_loader
from immich_memories.config.loader import Config
from immich_memories.processing.hardware import HWAccelBackend, HWAccelCapabilities
from immich_memories.processing.hardware_detection import (
    _cached_hardware_detection,
    detect_hardware_acceleration,
)

_ORDER = (
    ("NVIDIA", HWAccelBackend.NVIDIA),
    ("Apple", HWAccelBackend.APPLE),
    ("Intel QSV", HWAccelBackend.QSV),
    ("VAAPI", HWAccelBackend.VAAPI),
)


def _encodes(backend: HWAccelBackend) -> HWAccelCapabilities:
    return HWAccelCapabilities(
        backend=backend, supports_h264_encode=True, supports_h265_encode=True
    )


class _Host:
    """What each backend's probe answers on a pretend host, and which probes ran."""

    def __init__(self, *working: HWAccelBackend) -> None:
        self.working = set(working)
        self.probed: list[HWAccelBackend] = []

    def _detector(self, backend: HWAccelBackend) -> Callable[[], HWAccelCapabilities | None]:
        def probe() -> HWAccelCapabilities | None:
            self.probed.append(backend)
            if backend in self.working:
                return _encodes(backend)
            # Listed by FFmpeg, and the test frame failed: what a QSV without its runtime says.
            return HWAccelCapabilities(backend=backend)

        return probe

    def detectors(self):
        return tuple((name, backend, self._detector(backend)) for name, backend in _ORDER)


@pytest.fixture
def host() -> Iterator[Callable[..., _Host]]:
    _cached_hardware_detection.forget(hits=True)

    def make(*working: HWAccelBackend) -> _Host:
        fake = _Host(*working)
        # WHY: each detector runs FFmpeg against the real GPU; no unit test may reach it.
        patcher = patch("immich_memories.processing.hardware_detection._detectors", fake.detectors)
        patcher.start()
        started.append(patcher)
        return fake

    started: list = []
    yield make
    for patcher in started:
        patcher.stop()
    _cached_hardware_detection.forget(hits=True)


@pytest.fixture
def pinned(monkeypatch) -> Callable[[str], None]:
    def pin(backend: str) -> None:
        monkeypatch.setattr(config_loader, "_config", Config(hardware={"backend": backend}))

    return pin


def test_a_working_pin_is_the_only_backend_probed(host):
    fake = host(HWAccelBackend.NVIDIA, HWAccelBackend.VAAPI)

    caps = detect_hardware_acceleration("vaapi")

    assert caps.backend is HWAccelBackend.VAAPI
    assert caps.fallback_from == ""
    assert fake.probed == [HWAccelBackend.VAAPI]


def test_a_dead_pin_falls_back_to_the_working_hardware_and_says_so_once(host, caplog):
    host(HWAccelBackend.VAAPI)

    with caplog.at_level(logging.INFO, logger="immich_memories.processing.hardware_detection"):
        caps = detect_hardware_acceleration("qsv")
        # A later job looks again, since the pin may only have been busy, and stays quiet.
        detect_hardware_acceleration("qsv", retry_missed=True)

    assert caps.backend is HWAccelBackend.VAAPI
    assert caps.fallback_from == "qsv"
    said = [r for r in caplog.records if "qsv" in r.getMessage()]
    assert len(said) == 1
    assert said[0].levelno == logging.WARNING
    assert "vaapi" in said[0].getMessage()


def test_a_dead_pin_with_no_working_hardware_encodes_in_software(host, caplog):
    host()

    with caplog.at_level(logging.WARNING, logger="immich_memories.processing.hardware_detection"):
        caps = detect_hardware_acceleration("qsv")

    assert caps.backend is HWAccelBackend.NONE
    assert caps.fallback_from == "qsv"
    assert "software" in caplog.records[0].getMessage()


def test_auto_takes_the_first_working_backend_in_order(host):
    fake = host(HWAccelBackend.QSV, HWAccelBackend.VAAPI)

    caps = detect_hardware_acceleration("auto")

    assert caps.backend is HWAccelBackend.QSV
    assert caps.fallback_from == ""
    assert fake.probed == [HWAccelBackend.NVIDIA, HWAccelBackend.APPLE, HWAccelBackend.QSV]


def test_none_probes_nothing(host):
    fake = host(HWAccelBackend.VAAPI)

    assert detect_hardware_acceleration("none").backend is HWAccelBackend.NONE
    assert fake.probed == []


def test_without_an_argument_the_configured_pin_decides(host, pinned):
    fake = host(HWAccelBackend.NVIDIA, HWAccelBackend.VAAPI)
    pinned("vaapi")

    assert detect_hardware_acceleration().backend is HWAccelBackend.VAAPI
    assert fake.probed == [HWAccelBackend.VAAPI]


def test_preflight_warns_about_a_dead_pin_and_names_the_backend_in_use(host):
    from immich_memories.preflight import CheckStatus, check_hardware

    host(HWAccelBackend.VAAPI)

    result = check_hardware(backend="qsv")

    assert result.status is CheckStatus.WARNING
    assert "qsv" in result.message
    assert "VAAPI" in result.message


def test_preflight_names_software_when_a_dead_pin_has_no_alternative(host):
    from immich_memories.preflight import CheckStatus, check_hardware

    host()

    result = check_hardware(backend="qsv")

    assert result.status is CheckStatus.WARNING
    assert "qsv" in result.message
    assert "software" in result.message


def test_preflight_reports_a_working_pin_as_is(host):
    from immich_memories.preflight import CheckStatus, check_hardware

    host(HWAccelBackend.VAAPI)

    result = check_hardware(backend="vaapi")

    assert result.status is CheckStatus.OK
    assert result.message.startswith("VAAPI")


def test_the_hardware_command_shows_the_backend_the_film_uses(host, tmp_path):
    from immich_memories.cli import main

    host(HWAccelBackend.VAAPI)
    config = tmp_path / "config.yaml"
    config.write_text("hardware:\n  backend: qsv\n")

    result = CliRunner().invoke(main, ["--config", str(config), "hardware"])

    assert result.exit_code == 0, result.output
    note, table = result.output.split("films use the backend below")
    assert "hardware.backend is qsv, unusable here" in note
    assert "VAAPI" in table


def test_the_run_record_names_the_backend_the_film_uses(host, pinned):
    from immich_memories.tracking.system_info import _get_hw_accel_backend

    host(HWAccelBackend.NVIDIA, HWAccelBackend.VAAPI)
    pinned("vaapi")

    assert _get_hw_accel_backend() == "vaapi"
