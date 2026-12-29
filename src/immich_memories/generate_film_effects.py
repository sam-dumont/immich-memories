"""What a render needs to know of its film to draw its effects, and what it says of them after.

A film rendered where it was planned reads it from its run's folder. A render worker has no such
folder: the app sends the same things with the cut (`processing.remote_render_effects`), and they
stay in memory there (`GenerationParams.film_effects`). Everything that draws asks here, so both
draw one film.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from immich_memories.analysis.dynamic.saved import read_dynamic_plan
from immich_memories.analysis.structure.group_material import plays_without_speech
from immich_memories.audio.film_mood import read_plan
from immich_memories.tracks.library import track_library
from immich_memories.tracks.routes import FilmRoutes
from immich_memories.tracks.saved_routes import load_film_routes

if TYPE_CHECKING:
    from immich_memories.analysis.dynamic.units import DynamicPlan, Unit
    from immich_memories.generate import GenerationParams
    from immich_memories.processing.assembly_config import AssemblyClip

__all__ = ["DrawnEffects", "FilmEffects", "plan_of", "routes_of", "standing_photos"]


@dataclass(frozen=True, slots=True)
class FilmEffects:
    """What the app sent about a film's effects: its plan, the Live Photos that may stand still in
    a group, the extra pictures it let through, and the routes its maps draw."""

    plan: DynamicPlan | None = None
    standing: frozenset[str] = frozenset()
    pictures: frozenset[str] = frozenset()
    # WHY: tracebacks and logs print reprs, and this says where a family was.
    routes: FilmRoutes = field(default_factory=FilmRoutes, repr=False)


@dataclass(frozen=True, slots=True)
class DrawnEffects:
    """What became of a film's effects once it was drawn.

    `plan` has the units the film was laid out with, over `shots`: the cut's own, as they were
    prepared. `gone` are the extra pictures it went without, `kept` the photos that kept the
    length the cut gave them, and `undrawn` the units whose shots play instead. `left_out` says
    in words what isn't in the film, and `lasts` is how far past its cut the film was planned to run:
    the photos around what is lost take over its time up to there.
    """

    plan: DynamicPlan
    shots: tuple[AssemblyClip, ...] = field(default=(), repr=False)
    gone: tuple[str, ...] = ()
    kept: tuple[str, ...] = ()
    undrawn: tuple[str, ...] = ()
    left_out: tuple[str, ...] = ()
    lasts: float | None = None

    def record(self, sent: DynamicPlan) -> dict[str, Any]:
        """This as JSON values, for the app that `sent` the plan. Its units and passages are named
        by their place in it: a worker can leave some out, and never adds one."""
        return {
            "units": [
                {
                    "unit": next(n for n, one in enumerate(sent.units) if _made_from(unit, one)),
                    "pictures": [picture.asset_id for picture in unit.pictures],
                    "beats": unit.beats,
                }
                for unit in self.plan.units
            ],
            "passages": [sent.passages.index(passage) for passage in self.plan.passages],
            "settled": bool(self.plan.lengths),
            "gone": list(self.gone),
            "kept": list(self.kept),
            "undrawn": list(self.undrawn),
            "left_out": list(self.left_out),
            "lasts": self.lasts,
        }

    @classmethod
    def told(
        cls, record: Mapping[str, Any], sent: DynamicPlan, shots: Iterable[AssemblyClip]
    ) -> DrawnEffects:
        """What a worker's `record` says of the plan it was `sent`."""
        units = []
        for row in record["units"]:
            unit, left = sent.units[row["unit"]], set(row["pictures"])
            pictures = tuple(one for one in unit.pictures if one.asset_id in left)
            units.append(replace(unit, pictures=pictures, beats=row["beats"]))
        plan = replace(
            sent,
            units=tuple(units),
            passages=tuple(sent.passages[place] for place in record["passages"]),
            lengths=sent.lengths if record["settled"] else {},
        )
        gone, kept, undrawn, left_out = (
            tuple(map(str, record[name])) for name in ("gone", "kept", "undrawn", "left_out")
        )
        lasts = record["lasts"]
        return cls(plan, tuple(shots), gone, kept, undrawn, left_out, lasts)


def _made_from(unit: Unit, sent: Unit) -> bool:
    """Whether this is the unit that was sent, maybe at another length or with fewer pictures."""
    same = replace(unit, pictures=(), beats=None) == replace(sent, pictures=(), beats=None)
    return same and {*unit.chosen, *unit.extra} <= {*sent.chosen, *sent.extra}


def plan_of(params: GenerationParams) -> DynamicPlan | None:
    """The plan of the film's effects, None for a cut that has none.

    Raises `OSError` or `ValueError` for one that can't be trusted.
    """
    if params.film_effects is not None:
        return params.film_effects.plan
    folder = params.editorial_attempt_dir
    return None if folder is None else read_dynamic_plan(folder)


def standing_photos(params: GenerationParams) -> Collection[str]:
    """The playing Live Photos of the cut a group may show, as the plan was made with them."""
    if params.film_effects is not None:
        return params.film_effects.standing
    cut = read_plan(params.editorial_attempt_dir) or {}
    return {row["asset_id"] for row in cut.get("carriers") or () if plays_without_speech(row)}


def routes_of(params: GenerationParams) -> FilmRoutes:
    """The ways its maps draw, read again from the track files that are still there."""
    if params.film_effects is not None:
        return params.film_effects.routes
    folder = params.editorial_attempt_dir
    return FilmRoutes() if folder is None else load_film_routes(folder, track_library())
