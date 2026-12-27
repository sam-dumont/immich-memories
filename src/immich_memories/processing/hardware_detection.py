"""Hardware acceleration backend detection functions."""

from __future__ import annotations

import contextlib
import logging
import platform
import subprocess
from collections.abc import Callable, Iterable

from immich_memories.processing.hardware import (
    HWAccelBackend,
    HWAccelCapabilities,
    check_ffmpeg_decoder,
    check_ffmpeg_encoder,
    check_ffmpeg_hwaccel,
    configured_backend,
    probe_ffmpeg_encode,
)

logger = logging.getLogger(__name__)


def _encoder_works(encoder: str, *, upload: str | None = None) -> bool:
    """Listed by ffmpeg AND able to encode one frame — listing alone proves nothing (#343)."""
    return check_ffmpeg_encoder(encoder) and probe_ffmpeg_encode(["-c:v", encoder], upload=upload)


def _detect_nvidia() -> HWAccelCapabilities | None:
    """Detect NVIDIA GPU capabilities."""
    if not check_ffmpeg_hwaccel("cuda"):
        return None

    caps = HWAccelCapabilities(
        backend=HWAccelBackend.NVIDIA,
        cuda_available=True,
    )

    # Check for NVENC encoders
    caps.supports_h264_encode = _encoder_works("h264_nvenc")
    caps.supports_h265_encode = _encoder_works("hevc_nvenc")

    # Check for NVDEC decoders
    caps.supports_h264_decode = check_ffmpeg_decoder("h264_cuvid")
    caps.supports_h265_decode = check_ffmpeg_decoder("hevc_cuvid")

    # NVIDIA supports GPU scaling
    caps.supports_scaling = True

    # Try to get GPU info via nvidia-smi
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode == 0:
            parts = result.stdout.strip().split(", ")
            if parts:
                caps.device_name = parts[0]
            if len(parts) >= 2:
                with contextlib.suppress(ValueError):
                    caps.vram_mb = int(float(parts[1]))
    except (FileNotFoundError, subprocess.TimeoutExpired):
        caps.device_name = "NVIDIA GPU"

    # Check for OpenCV CUDA support
    try:
        import cv2

        caps.opencv_cuda = cv2.cuda.getCudaEnabledDeviceCount() > 0
    except (ImportError, AttributeError, cv2.error):
        caps.opencv_cuda = False

    return caps


def _detect_apple_chip_info(caps: HWAccelCapabilities) -> None:
    """Detect Apple Silicon chip generation and variant, updating caps in place."""
    _CHIP_GENERATIONS = ("M1", "M2", "M3", "M4")
    _CHIP_VARIANTS = ("Pro", "Max", "Ultra")

    try:
        result = subprocess.run(
            ["sysctl", "-n", "machdep.cpu.brand_string"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        chip_name = result.stdout.strip() if result.returncode == 0 else ""

        for gen in _CHIP_GENERATIONS:
            if gen in chip_name:
                caps.extra_info["chip_generation"] = gen
                break

        for variant in _CHIP_VARIANTS:
            if variant in chip_name:
                caps.extra_info["chip_variant"] = variant
                break

    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass


def _detect_apple_vram(caps: HWAccelCapabilities) -> None:
    """Apple Silicon shares system memory with the GPU, so the GPU's memory is the total."""
    result = subprocess.run(
        ["sysctl", "-n", "hw.memsize"],
        capture_output=True,
        text=True,
        timeout=5,
    )
    if result.returncode == 0:
        with contextlib.suppress(ValueError):
            caps.vram_mb = int(result.stdout.strip()) // (1024 * 1024)


def _detect_apple() -> HWAccelCapabilities | None:
    """Detect Apple VideoToolbox/Metal capabilities."""
    if platform.system() != "Darwin":
        return None

    if not check_ffmpeg_hwaccel("videotoolbox"):
        return None

    caps = HWAccelCapabilities(backend=HWAccelBackend.APPLE)

    # Check for VideoToolbox encoders
    caps.supports_h264_encode = check_ffmpeg_encoder("h264_videotoolbox")
    caps.supports_h265_encode = check_ffmpeg_encoder("hevc_videotoolbox")

    # VideoToolbox supports hardware decode for most formats
    caps.supports_h264_decode = True
    caps.supports_h265_decode = True
    caps.supports_scaling = True

    # Get Mac model/chip info
    try:
        result = subprocess.run(
            ["sysctl", "-n", "machdep.cpu.brand_string"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode == 0:
            caps.device_name = result.stdout.strip()

        # macOS is supported on Apple Silicon only.
        caps.extra_info["apple_silicon"] = True
        _detect_apple_chip_info(caps)
        _detect_apple_vram(caps)

    except (FileNotFoundError, subprocess.TimeoutExpired):
        caps.device_name = "Apple GPU"

    return caps


def _detect_vaapi() -> HWAccelCapabilities | None:
    """Detect VAAPI capabilities (Linux)."""
    if platform.system() != "Linux":
        return None

    if not check_ffmpeg_hwaccel("vaapi"):
        return None

    caps = HWAccelCapabilities(backend=HWAccelBackend.VAAPI)

    # Check for VAAPI encoders
    caps.supports_h264_encode = _encoder_works("h264_vaapi", upload="vaapi")
    caps.supports_h265_encode = _encoder_works("hevc_vaapi", upload="vaapi")

    # Check for VAAPI decoders
    caps.supports_h264_decode = check_ffmpeg_decoder("h264_vaapi") or check_ffmpeg_hwaccel("vaapi")
    caps.supports_h265_decode = check_ffmpeg_decoder("hevc_vaapi") or check_ffmpeg_hwaccel("vaapi")
    caps.supports_scaling = True

    # Try to get device info
    try:
        result = subprocess.run(
            ["vainfo"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode == 0:
            for line in result.stdout.split("\n"):
                if "Driver version" in line:
                    caps.device_name = line.split(":")[-1].strip()
                    break
    except (FileNotFoundError, subprocess.TimeoutExpired):
        caps.device_name = "VAAPI Device"

    return caps


def _detect_qsv() -> HWAccelCapabilities | None:
    """Detect Intel Quick Sync Video capabilities."""
    if not check_ffmpeg_hwaccel("qsv"):
        return None

    caps = HWAccelCapabilities(backend=HWAccelBackend.QSV)

    # Check for QSV encoders
    caps.supports_h264_encode = _encoder_works("h264_qsv", upload="qsv")
    caps.supports_h265_encode = _encoder_works("hevc_qsv", upload="qsv")

    # Check for QSV decoders
    caps.supports_h264_decode = check_ffmpeg_decoder("h264_qsv")
    caps.supports_h265_decode = check_ffmpeg_decoder("hevc_qsv")
    caps.supports_scaling = True

    caps.device_name = "Intel Quick Sync"

    return caps


def _detect_rkmpp() -> HWAccelCapabilities | None:
    """Detect the Rockchip video encoder (Linux on ARM64, FFmpeg built with rkmpp).

    Encode only, and H.264 only: the RK3588 encoder is 8-bit, so an H.265 film, which
    may be 10-bit HDR, stays on libx265.
    """
    if platform.system() != "Linux" or not check_ffmpeg_encoder("h264_rkmpp"):
        return None

    caps = HWAccelCapabilities(backend=HWAccelBackend.RKMPP, device_name="Rockchip MPP")
    caps.supports_h264_encode = probe_ffmpeg_encode(["-c:v", "h264_rkmpp"])
    return caps


def _detectors() -> tuple[
    tuple[str, HWAccelBackend, Callable[[], HWAccelCapabilities | None]], ...
]:
    """Probed in this order, first that can encode wins.

    Built per call rather than held as a constant, so patching one detector in a
    test patches the one this walks.
    """
    return (
        ("NVIDIA", HWAccelBackend.NVIDIA, _detect_nvidia),
        ("Apple", HWAccelBackend.APPLE, _detect_apple),
        ("Rockchip MPP", HWAccelBackend.RKMPP, _detect_rkmpp),
        ("Intel QSV", HWAccelBackend.QSV, _detect_qsv),
        ("VAAPI", HWAccelBackend.VAAPI, _detect_vaapi),
    )


def detect_hardware_acceleration(
    backend: str | None = None, *, retry_missed: bool = False
) -> HWAccelCapabilities:
    """The hardware the films encode with: the one answer every caller reads.

    `backend` is a `hardware.backend` value; left out, the loaded config's pin decides,
    so preflight, `immich-memories hardware`, the run record and the render agree.

    A probe where every encoder worked is kept for the process. One that found nothing,
    an encoder that could not open (a card busy for a moment), or a pin that fell back
    is kept only until `retry_missed` asks for a new look, which a long-lived worker
    does at the start of each job.
    """
    if retry_missed:
        _cached_hardware_detection.forget(hits=False)
    return _cached_hardware_detection(backend or configured_backend())


class _HardwareProbeCache:
    """Remember a complete probe for good, and one with a missing encoder for a job."""

    def __init__(self) -> None:
        self._found: dict[str, HWAccelCapabilities] = {}
        self._missed: dict[str, HWAccelCapabilities] = {}

    def __call__(self, backend: str) -> HWAccelCapabilities:
        if backend in self._found:
            return self._found[backend]
        if backend in self._missed:
            return self._missed[backend]
        caps = _probe_hardware(backend)
        # A card without one of the codecs is probed again each job: one ffmpeg frame.
        # So is a pin that fell back: the pinned card may only have been busy.
        complete = caps.supports_h264_encode and caps.supports_h265_encode
        if complete and not caps.fallback_from:
            self._found[backend] = caps
        else:
            self._missed[backend] = caps
        return caps

    def forget(self, *, hits: bool) -> None:
        """Drop the incomplete probes (a new job tries again), and the complete ones if asked."""
        self._missed.clear()
        if hits:
            self._found.clear()


def _probe_hardware(backend: str) -> HWAccelCapabilities:
    """Detect available hardware acceleration.

    `backend` is `hardware.backend`. `auto` walks NVIDIA, Apple, QSV, VAAPI and
    takes the first that can encode. Naming one probes that one and nothing else
    while it encodes. A named backend that cannot encode here falls back to the
    first other backend in that order that can, and to software only when none
    can; `fallback_from` keeps the pin so preflight can say it is dead.
    """
    logger.debug("Detecting hardware acceleration capabilities...")
    if backend == HWAccelBackend.NONE.value:
        return HWAccelCapabilities(backend=HWAccelBackend.NONE)
    detectors = _detectors()
    if backend == "auto":
        found = _first_that_encodes(detectors)
        if found:
            return found
        # The setup matrix reads this exact line (scripts' `parse_encoder`).
        logger.debug("No hardware acceleration detected, using software encoding")
        return HWAccelCapabilities(backend=HWAccelBackend.NONE)
    pinned = _first_that_encodes(d for d in detectors if d[1].value == backend)
    if pinned:
        return pinned
    # The fallback warning names what took over; the per-backend line would say it twice.
    caps = _first_that_encodes((d for d in detectors if d[1].value != backend), announce=False)
    caps = caps or HWAccelCapabilities(backend=HWAccelBackend.NONE)
    caps.fallback_from = backend
    _announce_fallback(backend, caps)
    return caps


def _first_that_encodes(
    detectors: Iterable[tuple[str, HWAccelBackend, Callable[[], HWAccelCapabilities | None]]],
    *,
    announce: bool = True,
) -> HWAccelCapabilities | None:
    passed_over: list[str] = []
    for name, _backend, detector in detectors:
        try:
            caps = detector()
        except (RuntimeError, OSError, subprocess.SubprocessError) as e:
            logger.debug(f"Error detecting {name}: {e}")
            continue
        if caps and caps.has_encoding:
            if announce:
                _announce_choice(name, caps, passed_over)
            return caps
        if caps:
            passed_over.append(name)
    return None


# A worker re-probes a dead pin each job; the fallback is news once per process.
_fallbacks_said: set[tuple[str, str]] = set()


def _announce_fallback(pin: str, caps: HWAccelCapabilities) -> None:
    said = (pin, caps.backend.value)
    if said in _fallbacks_said:
        return
    _fallbacks_said.add(said)
    if caps.backend is HWAccelBackend.NONE:
        logger.warning(
            "hardware.backend is pinned to %s, which does not encode here, and no other "
            "hardware encoder works either. Encoding in software.",
            pin,
        )
        return
    logger.warning(
        "hardware.backend is pinned to %s, which does not encode here. Encoding with %s instead.",
        pin,
        caps.backend.value,
    )


def _announce_choice(name: str, caps: HWAccelCapabilities, passed_over: list[str]) -> None:
    """Say which encoder the films use, and which listed one failed its test frame first.

    On an Intel chip QSV and VAAPI both drive the same encoder; which one a render got is
    worth one line, and so is why the one ahead of it in the order did not get it.
    """
    if not passed_over:
        logger.debug(f"Detected {name} hardware acceleration: {caps}")
        return
    logger.info(
        "Hardware encoding with %s: %s is built into FFmpeg but did not encode a test frame "
        "here (--verbose shows FFmpeg's error)",
        name,
        " and ".join(passed_over),
    )


_cached_hardware_detection = _HardwareProbeCache()
