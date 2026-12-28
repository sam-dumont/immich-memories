"""What a maker may know about the film it is built for, beside the cut itself."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from immich_memories.analysis.dynamic.cost import Machine
    from immich_memories.route_map.stretches import Surfaces
    from immich_memories.timeperiod import DateRange
    from immich_memories.tracks.line import Line
    from immich_memories.tracks.rules import SportFamily

__all__ = ["FilmContext"]


@dataclass(frozen=True, slots=True)
class FilmContext:
    """One film, read-only.

    `artifact_dir` holds the private results of the steps before this one; a maker reads there and
    writes nothing. `orientation` is None for a cut that didn't record one. `machine()` is
    what the film's effects are chosen for (`cost.runs_on`): looking for a graphics chip starts
    programs, so only a maker with something heavy to propose asks. `canvas` is the size selection
    planned the film for, None when it knew none. `surfaces()` says what a recorded way was on, as
    far as the settings let anybody be asked, and `maps` whether they allow a map of it. A new
    field takes a default, so the makers there are keep working.
    """

    artifact_dir: Path
    product: str
    date_ranges: tuple[DateRange, ...]
    people: tuple[str, ...] = ()
    orientation: str | None = None
    machine: Callable[[], Machine] | None = None
    canvas: tuple[int, int] | None = None
    surfaces: Callable[[Sequence[Line], SportFamily], Surfaces] | None = None
    maps: bool = True
