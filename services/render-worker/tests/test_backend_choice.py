"""The worker encodes on whichever GPU its host has, the way the app picks one."""

from unittest.mock import patch

import pytest
from immich_memories_render_worker.models import RenderRequest
from immich_memories_render_worker.native import NativeRenderer, gpu_capabilities
from immich_memories_render_worker.native_plan import worker_config
from immich_memories_render_worker.settings import WorkerSettings

from conftest import WORKER_TOKEN, render_request_body
from immich_memories.generate_dynamic import drawn_effects
from immich_memories.processing.hardware_detection import HWAccelBackend, HWAccelCapabilities
from immich_memories.route_map.names import ROUTE_TILTED


def _settings(**overrides) -> WorkerSettings:
    return WorkerSettings(
        token=WORKER_TOKEN,
        immich_url="http://immich.invalid",
        directory="/nonexistent-render-dir",
        **overrides,
    )


def test_the_backend_defaults_to_auto_and_reads_its_variable(monkeypatch):
    assert _settings().hardware_backend == "auto"
    monkeypatch.setenv("IMMICH_MEMORIES_RENDER_WORKER_HARDWARE_BACKEND", "vaapi")
    assert _settings().hardware_backend == "vaapi"


def test_an_unknown_backend_is_refused_at_start():
    with pytest.raises(ValueError, match="hardware_backend"):
        _settings(hardware_backend="cuda-please")


@pytest.mark.parametrize(
    ("backend", "encoders", "fallback_from"),
    [
        (HWAccelBackend.NVIDIA, ["h264_nvenc", "hevc_nvenc"], ""),
        (HWAccelBackend.QSV, ["h264_qsv", "hevc_qsv"], ""),
        (HWAccelBackend.VAAPI, ["h264_vaapi", "hevc_vaapi"], "qsv"),
        (HWAccelBackend.NONE, [], ""),
    ],
)
def test_capabilities_name_the_detected_backend_and_its_encoders(backend, encoders, fallback_from):
    found = HWAccelCapabilities(
        backend=backend,
        supports_h264_encode=backend is not HWAccelBackend.NONE,
        supports_h265_encode=backend is not HWAccelBackend.NONE,
        fallback_from=fallback_from,
    )
    # WHY: hardware detection and the title kernels are the machine boundary; CI has no GPU.
    with (
        patch(
            "immich_memories_render_worker.native.detect_hardware_acceleration",
            return_value=found,
        ) as detect,
        patch("immich_memories_render_worker.native.title_kernel_backend", return_value="CPU"),
        patch("immich_memories_render_worker.native._effects_machine", return_value="cpu"),
    ):
        capabilities = gpu_capabilities("auto")

    detect.assert_called_once_with("auto")
    assert capabilities == {
        "titles": "CPU",
        "encoders": encoders,
        "backend": backend.value,
        "fallback_from": fallback_from,
        "effects": sorted(drawn_effects() - {ROUTE_TILTED}),
        "effects_machine": "cpu",
    }


@pytest.mark.parametrize(
    ("machine", "kernels", "tilted"),
    [("gpu", "CUDA", True), ("gpu", "CPU", False), ("cpu", "Metal", False)],
)
def test_only_a_worker_with_a_gpu_and_working_kernels_offers_tilted_maps(machine, kernels, tilted):
    # WHY: choose the frame and kernel backends independently of the test host.
    with (
        patch(
            "immich_memories_render_worker.native.detect_hardware_acceleration",
            return_value=HWAccelCapabilities(HWAccelBackend.NVIDIA),
        ),
        patch("immich_memories_render_worker.native.title_kernel_backend", return_value=kernels),
        patch("immich_memories_render_worker.native._effects_machine", return_value=machine),
    ):
        assert (ROUTE_TILTED in gpu_capabilities()["effects"]) is tilted


def test_an_intel_host_reports_itself_accelerated():
    health = NativeRenderer(
        capabilities=lambda: {
            "titles": "Vulkan",
            "encoders": ["h264_vaapi", "hevc_vaapi"],
            "backend": "vaapi",
        }
    ).health()

    assert health["ready"] is True
    assert health["accelerated"] is True
    assert health["backend"] == "vaapi"


def test_a_dead_pin_falls_back_to_working_hardware_and_stays_ready():
    health = NativeRenderer(
        backend="qsv",
        capabilities=lambda: {
            "titles": "Vulkan",
            "encoders": ["h264_vaapi", "hevc_vaapi"],
            "backend": "vaapi",
            "fallback_from": "qsv",
        },
    ).health()

    assert health["ready"] is True
    assert health["accelerated"] is True
    assert health["backend"] == "vaapi"
    assert health["reason"] == (
        "hardware_backend is qsv, which does not encode here; encoding with vaapi instead"
    )
    assert "fallback_from" not in health


def test_a_dead_pin_with_no_hardware_left_renders_in_software_and_says_so():
    health = NativeRenderer(
        backend="vaapi",
        capabilities=lambda: {
            "titles": "CPU",
            "encoders": [],
            "backend": "none",
            "fallback_from": "vaapi",
        },
    ).health()

    assert health["ready"] is True
    assert health["accelerated"] is False
    assert "vaapi" in health["reason"]
    assert "software" in health["reason"]


def test_a_working_pin_has_no_reason():
    health = NativeRenderer(
        backend="vaapi",
        capabilities=lambda: {
            "titles": "Vulkan",
            "encoders": ["hevc_vaapi"],
            "backend": "vaapi",
            "fallback_from": "",
        },
    ).health()

    assert "reason" not in health


def test_the_render_config_uses_the_workers_backend():
    request = RenderRequest.model_validate(render_request_body())

    assert worker_config(request).hardware.backend == "auto"
    assert worker_config(request, backend="qsv").hardware.backend == "qsv"
