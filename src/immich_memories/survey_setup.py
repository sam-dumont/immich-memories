"""The rough setup the survey link carries: buckets, never a model name or an exact count.

Everything here is computed on this machine from detection the app already has, with no
network call. A detection that fails or takes too long answers `unknown`: the link must
never be slow to build, and a missing answer is better than a wrong one.
"""

from __future__ import annotations

import os
import platform
import threading
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from immich_memories.config.loader import Config

UNKNOWN = "unknown"
# Detection that does not answer in this long (a probe waiting on a driver) counts as unknown.
DETECTION_SECONDS = 3.0

Runs = Literal["docker", "macos", "linux", "windows", "other"]


def cores_bucket(cores: int | None) -> str:
    """CPU cores as `le4`, `5_8`, `9_16` or `gt16`."""
    if not cores or cores < 1:
        return UNKNOWN
    if cores <= 4:
        return "le4"
    if cores <= 8:
        return "5_8"
    return "9_16" if cores <= 16 else "gt16"


def ram_bucket(gigabytes: float | None) -> str:
    """Total RAM in GB as `le8`, `9_16`, `17_32`, `33_64` or `gt64`."""
    if not gigabytes or gigabytes <= 0:
        return UNKNOWN
    for limit, name in ((8, "le8"), (16, "9_16"), (32, "17_32"), (64, "33_64")):
        if gigabytes <= limit:
            return name
    return "gt64"


def runs_on(system: str, in_container: bool) -> Runs:
    """How the app runs: a container wins over the host system under it."""
    if in_container:
        return "docker"
    return {"darwin": "macos", "linux": "linux", "windows": "windows"}.get(system.lower(), "other")  # type: ignore[return-value]


def _detect_all(detections: dict[str, Callable[[], str]], seconds: float) -> dict[str, str]:
    """Run the detections side by side on daemon threads, within one shared deadline.

    A detection that fails or has not answered by the deadline is `unknown`.
    """
    answers: dict[str, str] = {}

    def work(name: str, detect: Callable[[], str]) -> None:
        try:
            answers[name] = detect()
        except Exception:  # noqa: BLE001 - any detection failure is "unknown", never an error
            answers[name] = UNKNOWN

    threads = [
        threading.Thread(target=work, args=(name, detect), daemon=True)
        for name, detect in detections.items()
    ]
    for thread in threads:
        thread.start()
    deadline = time.monotonic() + seconds
    for thread in threads:
        thread.join(max(0.0, deadline - time.monotonic()))
    return {name: answers.get(name, UNKNOWN) for name in detections}


def _cores() -> str:
    count = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count()
    return cores_bucket(count)


def _ram() -> str:
    from immich_memories.tracking.system_info import get_ram_gb

    return ram_bucket(get_ram_gb())


def acceleration_type(backend: str, device_name: str, inference: tuple[bool, str]) -> str:
    """The kind of acceleration the app uses: `apple`, `nvidia`, `intel`, `amd`, `other` or `none`.

    The encoder backend the films render with decides. VAAPI serves Intel and AMD alike, so its
    driver line (from `vainfo`) tells them apart, and `other` when it names neither. With no
    hardware encoder, the local inference runtime's own report decides: CUDA is NVIDIA, Metal is
    Apple, any other runtime that says it has a GPU is `other`.
    """
    if backend in {"nvidia", "apple"}:
        return backend
    if backend == "qsv":
        return "intel"
    if backend == "rkmpp":
        return "other"
    if backend == "vaapi":
        driver = device_name.lower()
        if "intel" in driver:
            return "intel"
        return "amd" if "amd" in driver or "radeon" in driver else "other"
    available, reason = inference
    if not available:
        return "none"
    reason = reason.lower()
    if "cuda" in reason:
        return "nvidia"
    return "apple" if "metal" in reason else "other"


def _acceleration() -> str:
    """Which acceleration this machine has, from the detection the app already runs."""
    from immich_memories.config.compute import local_inference_acceleration
    from immich_memories.processing.hardware import detect_hardware_acceleration

    caps = detect_hardware_acceleration()
    return acceleration_type(
        str(caps.backend.value), caps.device_name, local_inference_acceleration()
    )


def _runs() -> str:
    from immich_memories.preflight_output import running_in_container

    return runs_on(platform.system(), running_in_container())


def _tier(config: Config | None) -> str:
    """The resolved product tier (`auto` is already resolved on a loaded config)."""
    tier = getattr(config, "tier", None)
    return tier if tier in {"basic", "gpu", "full"} else UNKNOWN


def music_generated(config: Config | None) -> str:
    """Whether this install is set up to generate music, from config and local files only.

    API mode counts as configured without calling the server; local mode needs Flash or an
    ACE-Step install on disk.
    """
    if config is None:
        return UNKNOWN
    settings = config.ace_step
    if not settings.enabled:
        return "no"
    if settings.mode == "api":
        return "yes" if (settings.flash_api_url or settings.api_url) else "no"
    from immich_memories.audio.generators import flash_environment
    from immich_memories.audio.generators.ace_step_isolated import isolated_python
    from immich_memories.audio.generators.ace_step_runtime import is_ace_step_importable

    local = flash_environment.is_ready() or isolated_python() or is_ace_step_importable()
    return "yes" if local else "no"


def setup_params(config: Config | None = None) -> dict[str, str]:
    """The link's setup parameters: tier, music, cores, acceleration (as `gpu`), ram, runs."""
    measured = _detect_all(
        {
            "music": lambda: music_generated(config),
            "cores": _cores,
            "gpu": _acceleration,
            "ram": _ram,
            "runs": _runs,
        },
        DETECTION_SECONDS,
    )
    return {"tier": _tier(config)} | measured
