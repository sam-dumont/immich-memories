"""Render workers for tests that only need what one says of itself."""

from __future__ import annotations

from collections.abc import Iterable

from immich_memories.config.loader import Config
from immich_memories.processing.render_worker_abilities import remember_abilities


def with_worker(config: Config, effects: Iterable[str] | None = None, *, gpu: bool = False) -> None:
    """Have a worker make the films of `config`: one that names these effects, None for one from
    before there were any. It is never asked."""
    config.render.worker_base_url = config.render.worker_base_url or "http://127.0.0.1:9"
    health: dict[str, object] = {"contract_version": 4}
    if effects is not None:
        health |= {"effects": sorted(effects), "effects_machine": "gpu" if gpu else "cpu"}
    remember_abilities(config.render, health)
