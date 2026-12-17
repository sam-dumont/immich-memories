"""Which ACE-Step DiT a render loads when the config says `auto`.

The 4B XL turbo model sounds brighter and degenerates less often than the 2B turbo model,
but it needs about twice the memory. `auto` takes XL where the host has room for it: a Mac
with 64 GB or more of unified memory, or an NVIDIA GPU with 16 GB or more. A host below
that does not load the 2B model: `ace_step_music_path` sends its films to the bundled
library, and an XL load that fails ends there too. A variant written in the config is used
as written.

ACE Music V1 Flash comes before all of this: on a host that holds it and has it installed,
`auto` generates with Flash (`ace_step_music_path`), and the variants above are what `auto`
falls back to on a host that does not.
"""

from __future__ import annotations

import platform
import subprocess
from dataclasses import dataclass

from immich_memories.audio.generators.flash_plan import (
    APPLE_FLOOR_GIB,
    FlashPlan,
    host_ram_gib,
    nvidia_card,
    plan_for_apple,
    plan_for_gpu,
    rungs,
)

AUTO_VARIANT = "auto"
FLASH_VARIANT = "flash"
XL_VARIANT = "xl-turbo"
BASE_VARIANT = "turbo"

_XL_UNIFIED_MEMORY_GIB = 64.0
# A card sold as 16 GB reports 15.6-16 GiB once the driver keeps its share.
_XL_GPU_MEMORY_GIB = 15.5


@dataclass(frozen=True)
class HostMemory:
    """Total memory the music models can use: unified on Apple Silicon, else GPU VRAM."""

    unified_gib: float | None = None
    gpu_gib: float | None = None
    # Apple silicon only: the chip's name ("Apple M5 Max"), which decides streamed or staged.
    chip: str = ""
    # NVIDIA only: the card's compute capability and the memory this process may use.
    compute_cap: float | None = None
    host_ram_gib: float | None = None


def choose_model_variant(configured: str, host: HostMemory) -> str:
    """The variant to load: the configured one, or for `auto` the one this host holds."""
    if configured.strip().lower() != AUTO_VARIANT:
        return configured
    return XL_VARIANT if xl_fits(host) else BASE_VARIANT


def is_xl(variant: str) -> bool:
    """Whether a variant or DiT model name is one of the 4B XL models."""
    return "xl" in variant.strip().lower()


def xl_fits(host: HostMemory) -> bool:
    """Whether this host has the memory the XL model needs."""
    return (host.unified_gib or 0.0) >= _XL_UNIFIED_MEMORY_GIB or (
        host.gpu_gib or 0.0
    ) >= _XL_GPU_MEMORY_GIB


def flash_plan(host: HostMemory) -> FlashPlan | None:
    """How Flash runs on this host, or None when the host cannot hold it."""
    if host.unified_gib is not None:
        if host.unified_gib < APPLE_FLOOR_GIB:
            return None
        return plan_for_apple(host.chip)
    return plan_for_gpu(host.gpu_gib, host.compute_cap, host.host_ram_gib) if host.gpu_gib else None


def flash_rungs(host: HostMemory) -> tuple[FlashPlan, ...]:
    """Flash's plans for this host, best first; empty when the host cannot hold Flash."""
    plan = flash_plan(host)
    return rungs(plan) if plan else ()


def flash_fits(host: HostMemory) -> bool:
    """Whether this host has the memory ACE Music V1 Flash needs."""
    return flash_plan(host) is not None


def is_flash(variant: str) -> bool:
    """Whether a configured model variant names Flash."""
    return variant.strip().lower() == FLASH_VARIANT


def is_auto(configured: str) -> bool:
    """Whether the config left the model choice to the host."""
    return configured.strip().lower() == AUTO_VARIANT


def _unified_memory_gib() -> float:
    from immich_memories.tracking.system_info import get_ram_gb

    return get_ram_gb()


def _gpu_memory_mb() -> int:
    from immich_memories.tracking.system_info import get_vram_mb

    return get_vram_mb()


def _chip_name() -> str:
    """The Apple chip's name from sysctl, or empty when it cannot be read."""
    try:
        result = subprocess.run(
            ["sysctl", "-n", "machdep.cpu.brand_string"],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return result.stdout.strip() if result.returncode == 0 else ""


def measure_host() -> HostMemory:
    """Read this host's unified memory (macOS) or its first NVIDIA GPU's memory."""
    if platform.system() == "Darwin":
        return HostMemory(unified_gib=_unified_memory_gib(), chip=_chip_name())
    vram_mb = _gpu_memory_mb()
    card = nvidia_card()
    return HostMemory(
        gpu_gib=vram_mb / 1024 if vram_mb else None,
        compute_cap=card[1] if card else None,
        host_ram_gib=host_ram_gib(),
    )


def resolve_model_variant(configured: str) -> str:
    """The configured variant, with `auto` decided by this host's memory."""
    if not is_auto(configured):
        return configured
    return choose_model_variant(configured, measure_host())
