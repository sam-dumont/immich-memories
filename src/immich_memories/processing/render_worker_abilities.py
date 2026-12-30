"""What the configured render worker can do for a film, asked before the film is planned.

A film's effects are planned for the machine that draws them, so the app asks the worker's
`/health` which ones it draws, once for a while. A worker from before effects names none: its films
are planned and rendered without. One that doesn't answer yet is taken for a plain processor of
this version, and is asked again when the film is sent.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import httpx

from immich_memories.config.unsupported import say_once

if TYPE_CHECKING:
    from immich_memories.config.loader import Config
    from immich_memories.config.models.render import RenderWorkerConfig

__all__ = [
    "WorkerAbilities",
    "draws_effects",
    "forget_abilities",
    "remember_abilities",
    "say_it_draws_none",
    "worker_abilities",
]

logger = logging.getLogger(__name__)

# The first contract with the song's bar lines, and with a clip that plays without its own sound.
SONG_CUES_CONTRACT = 4
# How long an answer counts, and how long none does.
_KNOWN_SECONDS, _SILENT_SECONDS = 600.0, 60.0
# How long planning waits for one: a machine that is off doesn't refuse, it says nothing.
_ASKING_SECONDS = 10.0
_known: dict[str, tuple[float, WorkerAbilities]] = {}
_lock = threading.Lock()


@dataclass(frozen=True, slots=True)
class WorkerAbilities:
    """`effects` are the ones it draws, none for a worker that can't be sent any. `on_gpu` says
    whether it works on the film's frames with a graphics chip. One that is `silent` counts as a
    worker of this version."""

    effects: frozenset[str] = frozenset()
    on_gpu: bool = False
    contract: int = SONG_CUES_CONTRACT
    silent: bool = False

    @property
    def draws_any(self) -> bool:
        return self.silent or bool(self.effects)

    def draws(self, effect: str | None) -> bool:
        return self.silent or effect in self.effects

    @classmethod
    def told(cls, health: Mapping[str, Any]) -> WorkerAbilities:
        effects = health.get("effects")
        contract = health.get("contract_version")
        return cls(
            frozenset(map(str, effects)) if isinstance(effects, list | tuple) else frozenset(),
            health.get("effects_machine") == "gpu",
            contract if isinstance(contract, int) else SONG_CUES_CONTRACT,
        )


def draws_effects(config: Config) -> bool:
    """Whether a film made with these settings can have effects at all: they are on, and the
    render worker, where one makes the film, draws some."""
    if not config.effects.enabled:
        return False
    return not config.render.enabled or worker_abilities(config.render).draws_any


def say_it_draws_none() -> None:
    """Say once that the films of this worker have no effects."""
    say_once(
        "The render worker is older than the app and draws no effects: the film shows its shots "
        "plainly. Update the render worker"
    )


def worker_abilities(settings: RenderWorkerConfig) -> WorkerAbilities:
    """What this worker said it can do, asked again when that was a while ago."""
    with _lock:
        told = _known.get(settings.worker_base_url)
        if told is not None and time.monotonic() < told[0]:
            return told[1]
    return _asked(settings)


def remember_abilities(settings: RenderWorkerConfig, health: Mapping[str, Any]) -> WorkerAbilities:
    """Keep what a worker just said of itself."""
    return _keep(settings, WorkerAbilities.told(health), _KNOWN_SECONDS)


def forget_abilities() -> None:
    """Ask every worker again."""
    with _lock:
        _known.clear()


def _asked(settings: RenderWorkerConfig) -> WorkerAbilities:
    try:
        health = _health(settings)
    except Exception as error:  # WHY: planning goes on; sending the film meets the same worker
        logger.info(
            "The render worker doesn't say which effects it draws (%s); they are chosen for a "
            "plain processor",
            type(error).__name__,
        )
        return _keep(settings, WorkerAbilities(silent=True), _SILENT_SECONDS)
    return remember_abilities(settings, health)


def _health(settings: RenderWorkerConfig) -> Mapping[str, Any]:
    timeout = min(_ASKING_SECONDS, settings.timeout_seconds)
    with httpx.Client(timeout=timeout, follow_redirects=False, trust_env=False) as http:
        answer = http.get(
            f"{settings.worker_base_url}/health",
            headers={"Authorization": f"Bearer {settings.worker_token}"},
        )
    answer.raise_for_status()
    health = answer.json()
    if "contract_version" not in health:
        raise ValueError("This address is not a render worker")
    return health


def _keep(settings: RenderWorkerConfig, able: WorkerAbilities, seconds: float) -> WorkerAbilities:
    with _lock:
        _known[settings.worker_base_url] = time.monotonic() + seconds, able
    return able
