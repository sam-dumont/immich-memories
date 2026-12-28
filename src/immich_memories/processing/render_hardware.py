"""Which hardware a film's render asked for and which encoder made it, said once per render.

A scheduled run's log otherwise ends on "Render complete" and nobody can tell whether the
GPU encoded the film or it fell back to x264 after a dead pin (#3128). Only backend and
encoder names go into the line: no device path, host or other config value.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

from immich_memories.processing.encoding_plan import EncodingPlan, OutputCodec
from immich_memories.processing.hardware import HWAccelBackend, HWAccelCapabilities

SOFTWARE = "software"

# FFmpeg names a hardware encoder after its API; anything else ran on the CPU.
_ENCODER_BACKENDS = {
    "_nvenc": HWAccelBackend.NVIDIA.value,
    "_videotoolbox": HWAccelBackend.APPLE.value,
    "_vaapi": HWAccelBackend.VAAPI.value,
    "_qsv": HWAccelBackend.QSV.value,
    "_rkmpp": HWAccelBackend.RKMPP.value,
}


@dataclass(frozen=True)
class RenderHardware:
    """The hardware one render asked for and the one that encoded the film."""

    encoder: str
    backend: str
    # The decode backend; "" when a render worker did not say.
    decode: str = ""
    # `hardware.backend`, "off" when hardware is turned off, "" when a worker chose.
    requested: str = ""
    # Why the film was not encoded on the asked hardware; empty when it was.
    reason: str = ""

    def line(self) -> str:
        """The one log line: encoder, backend, what was asked, decode, and why it fell back."""
        asked = f", asked {self.requested}" if self.requested else ""
        decode = f"; decode {self.decode}" if self.decode else ""
        text = f"Encoded with {self.encoder} (backend {self.backend}{asked}{decode})"
        return f"{text}: {self.reason}" if self.reason else text

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


def encoder_backend(encoder: str) -> str:
    """The hardware backend an FFmpeg video encoder runs on, or `software`."""
    return next(
        (backend for suffix, backend in _ENCODER_BACKENDS.items() if encoder.endswith(suffix)),
        SOFTWARE,
    )


def worker_render_hardware(plan: EncodingPlan, reported_backend: str | None) -> RenderHardware:
    """Describe a render worker's film: its encoder, and the backend it reported if it did.

    The worker picks its own backend, so nothing here was asked for; its reasons for a
    fallback arrive as degradations, logged on their own.
    """
    backend = encoder_backend(plan.encoder)
    if reported_backend and backend != SOFTWARE:
        backend = reported_backend
    return RenderHardware(encoder=plan.encoder, backend=backend)


def local_render_hardware(
    *,
    requested: str,
    hardware_enabled: bool,
    capabilities: HWAccelCapabilities | None,
    planned: EncodingPlan,
    used: EncodingPlan,
    decode: HWAccelCapabilities | None,
) -> RenderHardware:
    """Describe a render on this machine.

    `planned` is the plan the render started with and `used` the one that finished it,
    which is software when the hardware encoder failed mid-render.
    """
    return RenderHardware(
        encoder=used.encoder,
        backend=encoder_backend(used.encoder),
        decode=decode.backend.value if decode is not None else SOFTWARE,
        requested=requested if hardware_enabled else "off",
        reason=_reason(hardware_enabled, capabilities, planned, used),
    )


def _reason(
    hardware_enabled: bool,
    capabilities: HWAccelCapabilities | None,
    planned: EncodingPlan,
    used: EncodingPlan,
) -> str:
    software = encoder_backend(used.encoder) == SOFTWARE
    if not hardware_enabled:
        return "hardware encoding is off"
    if software and encoder_backend(planned.encoder) != SOFTWARE:
        return f"{planned.encoder} failed during the render"
    pin = capabilities.fallback_from if capabilities is not None else ""
    if pin:
        took_over = f"{encoder_backend(used.encoder)} took over" if not software else ""
        return f"{pin} does not encode here; " + (took_over or "no other hardware does")
    if not software:
        return ""
    if used.codec is OutputCodec.PRORES:
        return "ProRes is always encoded in software"
    if capabilities is None or capabilities.backend is HWAccelBackend.NONE:
        return "no hardware encoder found"
    return f"{capabilities.backend.value} has no {used.codec.value} encoder here"
