"""Which effects a film may use for what they cost, asked before it is planned.

The `tier` setting decides when the user chose one: `basic` keeps to cheap effects on any
machine, `gpu` and `full` allow all of them on any machine. With `auto`, the machine that renders
decides. That is not what `auto` resolves to: it says gpu because an inference service answers,
and the film may still be drawn by the processor of a small NAS.

A film's beats, its photos' lengths and its song are fitted to the planned effects, so an effect
that is too much for the machine is never planned: dropping it at the render would leave a song
made for another film. `COSTS` is the one place where an effect says what it costs, and
`make effects-bench` measures whether that is true.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from enum import StrEnum
from typing import TYPE_CHECKING

from immich_memories.processing.drawn_joins import (
    CARRY_ON,
    COLOUR,
    CROSSING,
    INSET,
    OPENING,
    PUNCH,
    WHIP,
)
from immich_memories.processing.face_run import FACE_RUN
from immich_memories.processing.group_grids import KINDS, ONE_PERSON
from immich_memories.processing.render_worker_abilities import worker_abilities
from immich_memories.processing.speed_ramp import SPEED_RAMP
from immich_memories.route_map.names import ROUTE_ABOVE, ROUTE_TILTED

if TYPE_CHECKING:
    from immich_memories.config.loader import Config

__all__ = [
    "CHEAP_MEMORY_MB",
    "COSTS",
    "Cost",
    "Machine",
    "allowance",
    "draws_slowly",
    "is_4k",
    "is_heavy",
    "rendering_machine",
    "runs_on",
]

# The most memory a cheap effect may take at full HD, FFmpeg's included: the app holds some of a
# small NAS's 4 GB itself.
CHEAP_MEMORY_MB = 1500
_LARGEST_HD_SIDE = 2560


class Cost(StrEnum):
    """What drawing an effect asks of a machine."""

    # On processors alone, a second of it takes no more of them than a second of a plain photo of
    # the film does, whatever the machine; and no more memory than above.
    CHEAP = "cheap"
    # Meant for a graphics chip that works on the frames themselves. It still draws without one,
    # slowly: `tier: gpu` may ask for it anywhere.
    HEAVY = "heavy"
    # Up to twice a photo's work each time it is drawn at full HD, which a film has little of;
    # heavy in 4K, where reading and writing that many frames is too much by itself.
    # A group stays under twice only when it is drawn once: drawn twice, it takes up to 3.3 times.
    HEAVY_IN_4K = "heavy in 4K"


class Machine(StrEnum):
    """Where a film is rendered, or what its effects are to be chosen for."""

    GPU = "gpu"
    # Also one with Intel's or AMD's built-in graphics: they encode, and may draw titles, but the
    # film's frames are worked on by the processor (`gpu_backend`).
    CPU = "cpu"
    # A render worker from before effects: a film rendered there has none. Another one is what it
    # says it is, one of the two above.
    WORKER = "worker"


# Every effect this version can draw or play, by name.
COSTS: Mapping[str, Cost] = {
    WHIP: Cost.CHEAP,
    PUNCH: Cost.CHEAP,
    COLOUR: Cost.CHEAP,
    INSET: Cost.CHEAP,
    # In a wide HDR film each of them takes more than a photo does.
    **dict.fromkeys(KINDS, Cost.HEAVY_IN_4K),
    ONE_PERSON: Cost.CHEAP,
    FACE_RUN: Cost.CHEAP,
    OPENING: Cost.HEAVY,
    CROSSING: Cost.CHEAP,
    CARRY_ON: Cost.CHEAP,
    # Marched over the heights once for every frame.
    ROUTE_TILTED: Cost.HEAVY,
    ROUTE_ABOVE: Cost.CHEAP,
    SPEED_RAMP: Cost.HEAVY_IN_4K,
}


def is_heavy(effect: str | None, *, in_4k: bool = False) -> bool:
    """Whether an effect is declared heavy for a film of this size. Every effect the app ships
    declares its cost (`tests/test_effects_bench.py`)."""
    cost = COSTS.get(effect or "", Cost.CHEAP)
    return cost is Cost.HEAVY or (in_4k and cost is Cost.HEAVY_IN_4K)


def runs_on(effect: str | None, machine: Machine, *, in_4k: bool = False) -> bool:
    """Whether a film made for this machine may use this effect, or a shot at another length
    (None)."""
    if machine is Machine.WORKER:
        return False
    return machine is Machine.GPU or not is_heavy(effect, in_4k=in_4k)


def is_4k(canvas: tuple[int, int]) -> bool:
    """Whether a film of this size counts as 4K: anything well over full HD."""
    return max(canvas) > _LARGEST_HD_SIDE


def rendering_machine(config: Config) -> Machine:
    """The machine these settings render on, read from what the render itself goes by."""
    from immich_memories.processing.gpu_frame_graph import gpu_backend
    from immich_memories.processing.hardware import detect_hardware_acceleration

    if config.render.enabled:
        worker = worker_abilities(config.render)
        if not worker.effects:
            return Machine.WORKER
        return Machine.GPU if worker.on_gpu else Machine.CPU
    if not config.hardware.enabled:
        return Machine.CPU
    found = detect_hardware_acceleration(config.hardware.backend)
    return Machine.CPU if gpu_backend(found) is None else Machine.GPU


def allowance(config: Config) -> Machine:
    """The machine this film's effects are chosen for: the chosen tier's, else the one that
    renders. `effects.heavy: false` leaves the cheap ones anywhere, and adds none."""
    machine = rendering_machine(config)
    if machine is Machine.WORKER:
        return machine
    if config.chosen_tier is not None:
        machine = Machine.CPU if config.chosen_tier == "basic" else Machine.GPU
    return machine if config.effects.heavy else Machine.CPU


def draws_slowly(
    config: Config, canvas: tuple[int, int], effects: Collection[str | None] | None = None
) -> bool:
    """Whether one of these effects (any the app has, without them) is heavy in a film of this
    size and this machine has only its processor for it."""
    in_4k = is_4k(canvas)
    asked = COSTS if effects is None else effects
    heavy = any(is_heavy(effect, in_4k=in_4k) for effect in asked)
    return heavy and rendering_machine(config) is Machine.CPU
