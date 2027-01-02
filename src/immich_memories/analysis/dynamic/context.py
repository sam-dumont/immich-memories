"""What a maker may know about the film it is built for, beside the cut itself."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from immich_memories.analysis.dynamic.cost import is_4k, level_of
from immich_memories.planning.memory_length import LONGEST_FILM_SECONDS
from immich_memories.route_map.names import ROUTE_TILTED

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from immich_memories.analysis.dynamic.cost import Level
    from immich_memories.processing.render_worker_abilities import WorkerAbilities
    from immich_memories.route_map.course import Course
    from immich_memories.route_map.stretches import Surfaced, Surfaces
    from immich_memories.timeperiod import DateRange
    from immich_memories.tracks.line import Line
    from immich_memories.tracks.routes import RouteDay
    from immich_memories.tracks.rules import SportFamily

__all__ = ["FilmContext"]


@dataclass(frozen=True, slots=True)
class FilmContext:
    """One film, read-only.

    `artifact_dir` holds the private results of the steps before this one; a maker reads there and
    writes nothing. `orientation` is None for a cut that didn't record one. `ceiling()` is
    the most the film's effects may take: looking for a graphics chip starts programs, so only a
    maker with an effect that isn't light asks (`may_have`). `canvas` is the size selection
    planned the film for, None when it knew none. `surfaces()` says what a recorded way was on, as
    far as the settings let anybody be asked. `automatic_length` is whether the app chose how long
    the film is and `target_seconds` is that length. `maps_can_follow()` says whether the renderer
    can draw a moving map camera quickly enough. `can_tilt_map()` checks the GPU even
    when the camera stays put.
    """

    artifact_dir: Path
    product: str
    date_ranges: tuple[DateRange, ...]
    people: tuple[str, ...] = ()
    orientation: str | None = None
    ceiling: Callable[[], Level] | None = None
    canvas: tuple[int, int] | None = None
    surfaces: Callable[[Sequence[Line], SportFamily], Surfaces] | None = None
    automatic_length: bool = False
    target_seconds: float = 0.0
    maps_can_follow: Callable[[], bool] | None = None
    can_tilt_map: Callable[[], bool] | None = None
    worker: WorkerAbilities | None = None
    route_stops: Callable[[RouteDay, Course, Sequence[Surfaced]], list[float]] | None = None

    @property
    def may_grow(self) -> float:
        """How much longer its effects may make it: a length somebody asked for is kept, and the
        app never chooses a longer film than `LONGEST_FILM_SECONDS`."""
        return (
            max(0.0, LONGEST_FILM_SECONDS - self.target_seconds) if self.automatic_length else 0.0
        )

    def may_have(self, effect: str) -> bool:
        """Whether an effect takes no more than the film's effects may, at its size."""
        in_4k = self.canvas is not None and is_4k(self.canvas)
        if self.worker and not self.worker.draws(effect):
            return False
        if self.ceiling and level_of(effect, in_4k=in_4k) > self.ceiling():
            return False
        return effect != ROUTE_TILTED or self.can_tilt_map is None or self.can_tilt_map()
