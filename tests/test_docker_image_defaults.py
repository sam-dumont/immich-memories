"""Image defaults packagers used to override: model cache on the volume, start period, Intel GPU."""

from __future__ import annotations

import re

import yaml

from tests.test_docker_contract import (
    REPO_ROOT,
    _dockerfile,
    _final_stage_instructions,
    _logical_instructions,
)


def _state_volume_mount() -> str:
    compose = yaml.safe_load((REPO_ROOT / "docker-compose.yml").read_text())
    volumes = compose["services"]["immich-memories"]["volumes"]
    return next(
        str(v).split(":")[1] for v in volumes if str(v).startswith("immich-memories-config:")
    )


def test_image_keeps_detector_models_on_the_state_volume() -> None:
    """The Hugging Face default (~/.cache) is outside the volume: a recreate re-downloaded them."""
    dockerfile = _logical_instructions(_dockerfile())
    match = re.search(
        r"ENV IMMICH_MEMORIES_EDITORIAL__PREPARATION__DETECTOR_CACHE_DIR=(\S+)", dockerfile
    )
    assert match, "Dockerfile must put the detector cache on the state volume"

    assert match.group(1).startswith(_state_volume_mount() + "/")


def test_healthcheck_gives_a_first_boot_two_minutes_to_migrate() -> None:
    dockerfile = _logical_instructions(_dockerfile())
    match = re.search(r"HEALTHCHECK .*--start-period=(\S+)", dockerfile)

    assert match and match.group(1) == "2m"


def test_amd64_image_carries_the_intel_qsv_runtime_and_vulkan_drivers() -> None:
    """QSV needs oneVPL's GPU runtime; titles and libplacebo need a Vulkan driver for the chip."""
    amd64 = next(
        line
        for line in _final_stage_instructions(_dockerfile())
        if "dpkg --print-architecture" in line and "amd64" in line
    )
    branch = amd64.split('= "amd64" ]; then', 1)[1].split(" fi ", 1)[0]

    assert "libmfx-gen1.2" in branch.split()
    assert "mesa-vulkan-drivers" in branch.split()
    # lavapipe is Vulkan on the CPU; a probe that picked it would be slower than the CPU path.
    assert "rm -f /usr/share/vulkan/icd.d/lvp_icd.*.json" in branch


def test_amd64_image_takes_only_the_non_free_ihd_driver_from_non_free() -> None:
    """The non-free iHD build carries Intel's prebuilt kernels (AV1 encode on Arc); nothing
    else in non-free may come in with it, and its licence ships in the image."""
    instructions = _final_stage_instructions(_dockerfile())
    amd64 = next(
        line for line in instructions if "dpkg --print-architecture" in line and "amd64" in line
    )
    branch = amd64.split('= "amd64" ]; then', 1)[1].split(" fi ", 1)[0]

    assert "intel-media-va-driver-non-free" in branch.split()
    assert "intel-media-va-driver" not in branch.split()
    assert "Components: non-free\\n" in branch
    pin = branch.split("non-free-intel-media-only", 1)[0]
    # apt takes the first entry that matches: the one package first, then everything else -1.
    assert pin.index("Pin-Priority: 500") < pin.index("Package: *")
    assert "Pin-Priority: -1" in pin
    licence = "/usr/share/licenses/intel-media-driver-non-free/copyright"
    assert any(i.startswith("COPY ") and i.endswith(licence) for i in instructions)
    copyright_file = REPO_ROOT / "docker/licenses/intel-media-driver-non-free.copyright"
    assert "License: Expat" in copyright_file.read_text()
