"""Adapter boundary between the worker lifecycle and the application's renderer."""

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from immich_memories.processing.encoding_plan import EncodingPlan
from immich_memories.processing.film_timeline import ShotTimes
from immich_memories.processing.output_contract import OutputProbe
from immich_memories_render_worker.models import RenderRequest


@dataclass(frozen=True)
class RenderArtifact:
    path: Path
    encoding_plan: EncodingPlan
    probe: OutputProbe | None = None
    # The assembler is the only place the final sequence and its transitions
    # coexist, so a caller mixing music later cannot work these out itself.
    music_mute_windows: list[tuple[float, float]] | None = None
    # When each shot starts in the film and how long it holds, by asset id.
    shot_times: ShotTimes = field(default_factory=dict)
    # Everything the film plays, in order, each with the join it leaves by (`film_parts`).
    film_parts: list[dict] = field(default_factory=list)
    clips: tuple[dict, ...] = ()
    degradations: tuple[str, ...] = field(default=())
    # The encoder family the film actually used, after any fallback from a dead pin.
    backend: str | None = None
    # Shots an Immich outage left with less than was chosen (a burst as its still).
    shots_lessened: int = 0
    # What became of the film's effects; None for a film that has none.
    effects: dict | None = None


class Renderer(Protocol):
    def health(self) -> dict: ...
    def render(
        self, request: RenderRequest, directory: Path, progress: Callable[[str, float, str], None]
    ) -> RenderArtifact: ...
