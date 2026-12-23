"""What to tell someone whose NVIDIA card won't encode or decode, read from FFmpeg's output.

FFmpeg prints `The minimum required Nvidia driver for nvenc is ...` both when the driver is
too old and when the container never got `libnvidia-encode`, so that line alone sent people
with a current driver to update it. The missing library is looked for first.
"""

from __future__ import annotations

import contextlib
import re
import subprocess
from pathlib import Path

NVIDIA_DOCS = "https://sam-dumont.github.io/immich-memories/docs/run/hardware#nvidia"

_VIDEO_LIBRARY = re.compile(r"cannot load (libnvidia-encode|libnvcuvid)", re.IGNORECASE)
_NO_DEVICE = re.compile(r"cannot load libcuda|cuda_error_no_device", re.IGNORECASE)
_API_TOO_OLD = re.compile(
    r"required nvenc api version\. required: ([\d.]+) found: ([\d.]+)", re.IGNORECASE
)
_MINIMUM_DRIVER = re.compile(r"minimum required nvidia driver for nvenc is (\S+)", re.IGNORECASE)
_KERNEL_MODULE = Path("/proc/driver/nvidia/version")


def nvidia_failure_advice(output: str, *, gpu_visible: bool) -> str | None:
    """The line someone can act on for a failed NVENC or NVDEC run, or None for no known cause.

    ``gpu_visible`` is whether this process was handed a card at all. Without one, FFmpeg
    not finding a device is what a machine with no NVIDIA GPU looks like, and says nothing.
    """
    library = _VIDEO_LIBRARY.search(output)
    if library and (gpu_visible or library[1].lower() == "libnvidia-encode"):
        return (
            f"the NVIDIA video library {library[1].lower()} is missing; the driver version is not "
            "the problem. The container needs the `video` driver capability "
            "(NVIDIA_DRIVER_CAPABILITIES=compute,video,utility,graphics) and a container runtime "
            f"that passes it on: {NVIDIA_DOCS}"
        )
    if _NO_DEVICE.search(output):
        if not gpu_visible:
            return None
        return (
            "FFmpeg found no NVIDIA device. The container needs a GPU reserved for it and the "
            f"NVIDIA runtime: {NVIDIA_DOCS}"
        )
    return _old_driver(output)


def _old_driver(output: str) -> str | None:
    minimum, api = _MINIMUM_DRIVER.search(output), _API_TOO_OLD.search(output)
    if not (minimum or api):
        return None
    installed = f"the NVIDIA driver here is {installed_driver() or 'of an unknown version'}"
    # FFmpeg prints "(unknown)" when it was built on newer headers than it has a table for.
    if minimum and minimum[1][0].isdigit():
        needs = f"and this FFmpeg needs {minimum[1]} or newer"
    elif api:
        needs = f"with NVENC API {api[2]}, and this FFmpeg needs {api[1]}"
    else:
        needs = "and this FFmpeg needs a newer one"
    return f"{installed}, {needs}. Update the NVIDIA driver on the host: {NVIDIA_DOCS}"


def installed_driver() -> str | None:
    """The host's NVIDIA driver version: `nvidia-smi`, else the kernel module's own file."""
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=driver_version", "--format=csv,noheader"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout.split()[0]
    try:
        module = re.search(r"\b\d{3}\.\d+(\.\d+)?\b", _KERNEL_MODULE.read_text())
    except OSError:
        return None
    return module[0] if module else None
