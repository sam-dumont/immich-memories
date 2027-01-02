"""Which effects a film may use, asked before it is planned.

Explicit levels keep their effects on replay, subject to the renderer's capabilities. For local
automatic selection this ceiling only decides what can be proposed. The fitted plan in
render_budget.py charges the measured time of each effect before the song is made.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from enum import IntEnum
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
from immich_memories.processing.group_grids import (
    BURST,
    CAROUSEL,
    CLOUD,
    INSET_BURST,
    LARGE,
    MOSAIC,
    ONE_PERSON,
    SPLIT,
    STACK,
    STILLS,
    WALL,
)
from immich_memories.processing.group_grids import INSET as INSET_RUN
from immich_memories.processing.render_worker_abilities import draws_effects, worker_abilities
from immich_memories.processing.speed_ramp import SPEED_RAMP
from immich_memories.route_map.names import ROUTE_ABOVE, ROUTE_TILTED

if TYPE_CHECKING:
    from immich_memories.config.loader import Config
    from immich_memories.config.models.effects import EffectsConfig

__all__ = [
    "CHAIN",
    "CHAIN_BEATS",
    "EXTRA_SECONDS",
    "LEVELS",
    "LIGHT_MEMORY_MB",
    "LIVE_HOLD",
    "PARALLAX",
    "Level",
    "allowed",
    "can_tilt_map",
    "ceiling",
    "draws_slowly",
    "has_graphics_chip",
    "is_4k",
    "level_of",
    "maps_can_follow",
]

# The most memory a light effect may take at full HD, FFmpeg's included: the app holds some of a
# small NAS's 4 GB itself.
LIGHT_MEMORY_MB = 1500
LIVE_HOLD = "live_hold"
PARALLAX = "parallax"
CHAIN = "chain"
CHAIN_BEATS = 2
_LARGEST_HD_SIDE = 2560


class Level(IntEnum):
    """What an effect takes, and the most a film may have. Each one holds those before it."""

    NONE = 0
    LIGHT = 1
    MEDIUM = 2
    HEAVY = 3


# Measured over a plain 1080p cut of the same length, on two and eighteen processors.
# Price groups and maps by their time on screen. Joins and ramps cost once per use.
# The whip came in 0.08 seconds under plain on the larger machine, within control noise.
EXTRA_SECONDS = {
    WHIP: (2.42, 0.0, None),
    PUNCH: (5.41, 0.22, None),
    COLOUR: (3.87, 0.46, None),
    CROSSING: (3.76, 0.42, None),
    INSET: (7.63, 0.84, None),
    CARRY_ON: (12.49, 0.47, None),
    OPENING: (33.94, 2.24, None),
    SPEED_RAMP: (28.19, 2.75, None),
    LIVE_HOLD: (28.19, 2.75, None),  # provisional, not measured
    PARALLAX: (28.19, 2.75, None),  # provisional, not measured
    CHAIN: (28.19, 2.75, None),  # provisional, not measured
    FACE_RUN: (47.23, 5.97, 10.2),
    CLOUD: (29.36, 3.81, 9.0),
    MOSAIC: (19.70, 2.68, 7.8),
    INSET_RUN: (47.72, 3.73, 8.4),
    INSET_BURST: (47.72, 3.73, 8.4),  # provisional, not measured
    LARGE: (18.17, 2.98, 7.8),
    SPLIT: (18.17, 2.98, 7.8),  # provisional, not measured
    ONE_PERSON: (12.68, 2.48, 5.4),
    WALL: (25.84, 3.38, 6.6),
    CAROUSEL: (49.48, 5.02, 11.4),
    STACK: (49.48, 5.02, 11.4),  # provisional, not measured
    STILLS: (24.86, 2.52, 6.6),
    BURST: (24.86, 2.52, 6.6),  # provisional, not measured
    ROUTE_ABOVE: (13.27, 3.41, 15.0),
    ROUTE_TILTED: (17.97, 5.72, 15.0),
}


def _levels(effect: str, seconds: float) -> tuple[Level, Level]:
    # The tilted view needs a GPU even when its camera stands still.
    if effect == ROUTE_TILTED:
        return Level.HEAVY, Level.HEAVY
    # Thirty seconds is a fifth of the NAS render of a one-minute film.
    hd = Level.LIGHT if seconds <= 30 else Level.MEDIUM
    # The clock misses the search through hundreds of pictures.
    if effect in {FACE_RUN, ONE_PERSON, CARRY_ON}:
        hd = Level.MEDIUM
    return hd, Level.HEAVY if seconds > 15 else hd


LEVELS: Mapping[str, tuple[Level, Level]] = {
    effect: _levels(effect, seconds) for effect, (seconds, _, _) in EXTRA_SECONDS.items()
}


def level_of(effect: str | None, *, in_4k: bool = False) -> Level:
    """What an effect takes in a film of this size; a shot at another length (None) is light.
    Every effect the app ships has a level (`tests/test_effects_bench.py`)."""
    return LEVELS.get(effect or "", (Level.LIGHT, Level.LIGHT))[in_4k]


def is_4k(canvas: tuple[int, int]) -> bool:
    """Whether a film of this size counts as 4K: anything well over full HD."""
    return max(canvas) > _LARGEST_HD_SIDE


def has_graphics_chip(config: Config) -> bool:
    """Whether a graphics chip works on the film's frames where these settings render it. Intel's
    and AMD's built-in ones only encode, and may draw titles: the frames are the processor's."""
    from immich_memories.processing.gpu_frame_graph import gpu_backend
    from immich_memories.processing.hardware import detect_hardware_acceleration

    if config.render.enabled:
        return worker_abilities(config.render).on_gpu
    if not config.hardware.enabled:
        return False
    return gpu_backend(detect_hardware_acceleration(config.hardware.backend)) is not None


def can_tilt_map(config: Config) -> bool:
    """Whether the renderer has both hardware acceleration and working GPU map kernels."""
    if config.render.enabled:
        worker = worker_abilities(config.render)
        return worker.on_gpu and worker.draws(ROUTE_TILTED)
    from immich_memories.titles.gpu_work import kernels_run_on_a_gpu

    return has_graphics_chip(config) and kernels_run_on_a_gpu()


def maps_can_follow(config: Config) -> bool:
    """Whether the camera of a map may ride along where these settings render: drawn slowly, it
    takes many times the still one."""
    if config.render.enabled:
        return worker_abilities(config.render).on_gpu
    from immich_memories.route_map.gpu_view import draws_quickly

    return config.hardware.enabled and draws_quickly()


def ceiling(config: Config, canvas: tuple[int, int] | None = None) -> Level:
    """The most this film's effects may take: the level somebody chose, else what the chosen tier
    or the machine that renders does well."""
    if not draws_effects(config):
        return Level.NONE
    if config.effects.level != "auto":
        return Level[config.effects.level.upper()]
    if config.chosen_tier is not None:
        return Level.MEDIUM if config.chosen_tier == "basic" else Level.HEAVY
    # On a local HD cut the measured time decides, even on a processor alone.
    # A worker does not report its processor allowance, and 4K needs the old safeguards.
    if not config.render.enabled and canvas and not is_4k(canvas):
        return Level.HEAVY
    return Level.HEAVY if has_graphics_chip(config) else Level.MEDIUM


def allowed(effects: EffectsConfig, effect: str | None, *, in_4k: bool = False) -> bool:
    """Whether the setting allows an effect. The renderer checks GPU support separately."""
    if effects.level in ("off", "auto"):
        return effects.enabled
    return level_of(effect, in_4k=in_4k) <= Level[effects.level.upper()]


def draws_slowly(
    config: Config, canvas: tuple[int, int], effects: Collection[str | None] | None = None
) -> bool:
    """Whether one of these effects (any the film may have, without them) is heavy at this size
    and this machine has only its processor for it."""
    asked = LEVELS if effects is None else effects
    in_4k = is_4k(canvas)
    heavy = any(level_of(effect, in_4k=in_4k) is Level.HEAVY for effect in asked)
    return heavy and not has_graphics_chip(config)
