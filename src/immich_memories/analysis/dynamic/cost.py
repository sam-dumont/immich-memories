"""Which effects a film may use, asked before it is planned.

Explicit levels keep their set of effects when a saved film is opened again. For local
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
from immich_memories.processing.group_grids import KINDS, ONE_PERSON
from immich_memories.processing.render_worker_abilities import draws_effects, worker_abilities
from immich_memories.processing.speed_ramp import SPEED_RAMP
from immich_memories.route_map.names import ROUTE_ABOVE, ROUTE_TILTED

if TYPE_CHECKING:
    from immich_memories.config.loader import Config
    from immich_memories.config.models.effects import EffectsConfig

__all__ = [
    "CHAIN",
    "CHAIN_BEATS",
    "LEVELS",
    "LIGHT_MEMORY_MB",
    "LIVE_HOLD",
    "Level",
    "allowed",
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
CHAIN = "chain"
CHAIN_BEATS = 2
_LARGEST_HD_SIDE = 2560


class Level(IntEnum):
    """What an effect takes, and the most a film may have. Each one holds those before it."""

    NONE = 0
    # Nothing but the pictures and what every install knows of them, and on processors alone no
    # more work than the same seconds of a plain photo.
    LIGHT = 1
    # Includes searches through many pictures and layouts assembled from several photos.
    MEDIUM = 2
    # Also includes tilting the map and opening the canvas for the next shot.
    HEAVY = 3


# Every effect this version can draw or play, by name: its level at full HD and in 4K, where
# reading and writing that many frames is too much for a processor by itself.
LEVELS: Mapping[str, tuple[Level, Level]] = {
    WHIP: (Level.LIGHT, Level.LIGHT),
    PUNCH: (Level.LIGHT, Level.LIGHT),
    COLOUR: (Level.LIGHT, Level.LIGHT),
    INSET: (Level.LIGHT, Level.LIGHT),
    CROSSING: (Level.LIGHT, Level.LIGHT),
    ROUTE_ABOVE: (Level.LIGHT, Level.LIGHT),
    LIVE_HOLD: (Level.LIGHT, Level.LIGHT),
    CHAIN: (Level.LIGHT, Level.LIGHT),
    **dict.fromkeys(KINDS, (Level.MEDIUM, Level.HEAVY)),
    SPEED_RAMP: (Level.MEDIUM, Level.HEAVY),
    # Looks for eyes on up to 450 photos.
    FACE_RUN: (Level.MEDIUM, Level.MEDIUM),
    # Looks for the person's outline on up to 300.
    ONE_PERSON: (Level.MEDIUM, Level.MEDIUM),
    CARRY_ON: (Level.MEDIUM, Level.MEDIUM),
    OPENING: (Level.HEAVY, Level.HEAVY),
    # Marched over the heights once for every frame.
    ROUTE_TILTED: (Level.HEAVY, Level.HEAVY),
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


def maps_can_follow(config: Config) -> bool:
    """Whether the camera of a map may ride along where these settings render: drawn slowly, it
    takes many times the still one."""
    if config.render.enabled:
        return worker_abilities(config.render).on_gpu
    from immich_memories.route_map.gpu_view import draws_quickly

    return draws_quickly()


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
    """Whether the setting alone allows an effect, whatever the machine: a saved film keeps its
    effects when it is rendered on another one."""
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
