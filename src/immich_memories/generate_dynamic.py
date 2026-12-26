"""The render's side of the dynamic plan: which of a cut's units it draws, where, and how long.

A render replays the plan the cut kept and never makes a new one, less what the settings have
switched off since. Units are found by asset id and checked again against the shots that
really reached assembly: merged shared screens, lost sources and the owner's edits included.
What doesn't fit any more is left out alone.

The music is made before the film is drawn, for the film the plan makes (`planned_units`).
With no plan, one that can't be trusted, or a render worker, which doesn't know plans yet, the
film is its plain shots, and so is the one the music is made for.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from immich_memories.analysis.dynamic.cut import (
    CutShot,
    SettledCut,
    join_overlaps,
    longest_photo,
)
from immich_memories.analysis.dynamic.fit import FittedFilm, OnScreen, fit_units
from immich_memories.analysis.dynamic.saved import read_dynamic_plan
from immich_memories.analysis.dynamic.step import switched_on
from immich_memories.analysis.dynamic.timing import ROUNDING
from immich_memories.analysis.dynamic.units import GROUP, JOIN, RUN, DynamicPlan, Unit
from immich_memories.generate_extra_pictures import PictureFile, picture_files
from immich_memories.processing.beat_layout import drawn_at_length
from immich_memories.processing.join_policy import clip_facts
from immich_memories.processing.unit_moments import UnitMoments

if TYPE_CHECKING:
    from immich_memories.generate import GenerationParams
    from immich_memories.processing.assembly_config import AssemblyClip, AssemblySettings
    from immich_memories.processing.beat_cuts import StillLengths

logger = logging.getLogger(__name__)


# Where drawers write: a run's own scratch, cleared with it (`generate_clips`).
DRAWINGS_DIR = ".dynamic"


@dataclass(frozen=True, slots=True)
class UnitToDraw:
    """A unit for its drawer: how long it lasts, and when each picture enters and all leave.

    `enters` follows `unit.pictures`, None for a picture with no moment of its own. All are
    seconds from the unit's first frame, already on the song's beats when there are any.
    """

    unit: Unit
    seconds: float
    enters: tuple[float | None, ...]
    leaves: float | None


@dataclass(frozen=True, slots=True)
class Studio:
    """What a drawer may use, and the folder it writes to. `settings` has the canvas, and the
    song's beats once known. `pictures` has the file of every extra picture a unit names."""

    params: GenerationParams
    settings: AssemblySettings
    directory: Path
    pictures: Mapping[str, PictureFile]


# Draws a unit from the clips it stands for and returns the one clip that plays instead, never
# longer than asked. It is called again when the music's beat changes the unit's length.
Drawer = Callable[[UnitToDraw, "Sequence[AssemblyClip]", Studio], "AssemblyClip"]

# What this version can draw, by effect name, and the joins it can play: nothing yet. A join's
# effect is a `join_policy` kind, which the assembler plays from the clip before it.
_DRAWERS: Mapping[str, Drawer] = {}
_JOINS: frozenset[str] = frozenset()


def _usable_plan(params: GenerationParams) -> DynamicPlan | None:
    """The cut's plan with the units this render may and can draw, or None without any.

    Raises when the plan can't be read.
    """
    effects = params.config.effects
    if not effects.enabled or params.config.render.enabled:
        return None
    if params.editorial_attempt_dir is None or params.editorial_render_timing is None:
        return None
    plan = read_dynamic_plan(params.editorial_attempt_dir)
    if plan is None:
        return None
    wanted = [unit for unit in plan.units if switched_on(effects, unit.switch)]
    units = [unit for unit in wanted if unit.effect in (_JOINS if unit.kind == JOIN else _DRAWERS)]
    if len(units) < len(wanted):
        logger.info(
            "%d of the cut's effects are not ones this version draws", len(wanted) - len(units)
        )
    # The kept lengths were settled for every unit; with fewer they are worked out again.
    lengths = plan.lengths if len(units) == len(plan.units) else {}
    return replace(plan, units=tuple(units), lengths=lengths) if units else None


def _fitted(
    params: GenerationParams,
    plan: DynamicPlan,
    shots: Sequence[tuple[AssemblyClip, tuple[str, ...]]],
) -> FittedFilm:
    """The plan over these shots, each with the ones it shares a screen with."""
    assert params.editorial_render_timing is not None  # noqa: S101
    policy = params.editorial_render_timing["policy"]
    overlaps = join_overlaps(
        [clip_facts(shot) for shot, _ in shots], policy["transition"], policy["transition_duration"]
    )
    cut = SettledCut(
        tuple(
            CutShot(
                shot.asset_id,
                shot.duration,
                moving=not shot.is_photo,
                slot=slot if len(slot) > 1 else (),
                overlap_after=overlap,
            )
            for (shot, slot), overlap in zip(shots, overlaps, strict=True)
        ),
        longest_photo(params.config.photos.duration),
    )
    lengths = plan.lengths or None
    return fit_units(cut, plan.units, plan.beat_seconds, params.departed_sources, lengths)


def planned_units(params: GenerationParams, cut: dict[str, Any], directory: Path) -> dict[str, Any]:
    """The cut a film is laid out from before it is drawn, with its plan's units in place.

    A group is one still of its own length under its first shot's id, so everything that reads
    the laid-out film (the music's length and shape, the biggest moment) sees it as one shot.
    """
    try:
        plan = _usable_plan(params)
        return cut if plan is None else _cut_with_units(params, plan, cut, directory)
    except Exception:  # WHY: the render meets the same plan again, and says what is wrong
        logger.debug("The dynamic plan could not be laid out", exc_info=True)
        return cut


def _cut_with_units(
    params: GenerationParams, plan: DynamicPlan, cut: dict[str, Any], directory: Path
) -> dict[str, Any]:
    from immich_memories.generate_shot_layout import shot_layout
    from immich_memories.processing.planned_clips import planned_clips

    rows = {row["asset_id"]: row for row in cut["plan"]["clips"]}
    layout = params.shot_layout or shot_layout(params)
    slot_of = {key: slot.asset_ids for slot in layout.slots for key in slot.asset_ids}
    clips = planned_clips(params, list(rows.values()), directory)
    film = _fitted(params, plan, [(clip, slot_of.get(clip.asset_id, ())) for clip in clips])
    laid_out = []
    for screen in film.sequence:
        if screen.unit.kind == JOIN:
            continue
        row = rows[screen.shots[0]]
        seconds = film.lengths.get(screen.shots[0], screen.seconds)
        laid_out.append(row | {"end": row["start"] + seconds})
    changed = {"clips": laid_out, "extra_seconds": film.extra}
    if "shared_slots" in cut["plan"]:
        left = {row["asset_id"] for row in laid_out}
        changed["shared_slots"] = [
            slot for slot in cut["plan"]["shared_slots"] if set(slot) <= left
        ]
    return cut | {"plan": cut["plan"] | changed}


@dataclass
class UnitLengths:
    """The film's drawn units, drawn again at the length and moments the beat gave them."""

    studio: Studio
    drawers: Mapping[str, Drawer]
    units: dict[str, tuple[Unit, tuple[AssemblyClip, ...]]] = field(default_factory=dict)

    def can(self, clip: AssemblyClip) -> bool:
        return clip.asset_id in self.units

    def __call__(self, clip: AssemblyClip) -> AssemblyClip | None:
        unit, clips = self.units[clip.asset_id]
        assert clip.moments is not None  # noqa: S101
        try:
            return self.draw(unit, clips, clip.duration, clip.moments)
        except Exception:  # WHY: the one drawn for the plan is still there to play
            logger.debug("A unit could not be drawn at its beat length", exc_info=True)
            return None

    def draw(
        self, unit: Unit, clips: tuple[AssemblyClip, ...], seconds: float, moments: UnitMoments
    ) -> AssemblyClip:
        """The unit's one clip, under its first shot's id. Raises when it can't be drawn."""
        at = iter(moments.at)
        enters = tuple(None if row.enters is None else next(at) for row in unit.pictures)
        asked = UnitToDraw(unit, seconds, enters, next(at, None))
        drawn = self.drawers[unit.effect or ""](asked, clips, self.studio)
        if not 0 < drawn.duration <= seconds + ROUNDING:
            raise ValueError("A drawn unit is empty or longer than planned")
        first = unit.chosen[0]
        self.units[first] = (unit, clips)
        shots = tuple(shot for clip in clips for shot in (clip.cells or (clip,)))
        return replace(
            drawn,
            asset_id=first,
            moments=moments,
            is_photo=all(shot.is_photo for shot in shots),
            cells=shots if len(shots) > 1 else (),
            slot_timing=None,
            outgoing_transition=clips[-1].outgoing_transition,
        )


def _moments(row: OnScreen, beat_seconds: float) -> UnitMoments:
    unit = row.unit
    if unit.kind not in {GROUP, RUN}:
        return UnitMoments(least_seconds=row.least)
    planned = [*(picture.enters for picture in unit.pictures), unit.leaves]
    whole = max(unit.needs, key=lambda need: need.pictures)
    return UnitMoments(
        whole.comfortable, tuple(at for at in planned if at is not None), row.least
    ).spread(row.seconds)


def with_dynamic_units(
    params: GenerationParams,
    clips: list[AssemblyClip],
    settings: AssemblySettings,
    directory: Path,
    stills: StillLengths,
) -> tuple[list[AssemblyClip], float]:
    """The clips to assemble with the plan's units in place, and the seconds they add.

    `stills` draws the photos whose length changes to make room.
    """
    try:
        plan = _usable_plan(params)
        if plan is None:
            return clips, 0.0
        drawings = directory / DRAWINGS_DIR
        drawings.mkdir(parents=True, exist_ok=True)
        extras = [key for unit in plan.units for key in unit.extra]
        pictures = picture_files(params, extras, directory)
        gone = tuple(key for key in extras if key not in pictures)
        params = replace(params, departed_sources=(*params.departed_sources, *gone))
        lengths = UnitLengths(Studio(params, settings, drawings, pictures), _DRAWERS)
        film, extra, left_out = _drawn(params, plan, clips, lengths, stills)
    except Exception:  # WHY: an effect that can't be read costs the film nothing but itself
        logger.warning("The cut's effects could not be used; it renders without them")
        logger.debug("Dynamic plan unusable", exc_info=True)
        return clips, 0.0
    if left_out:
        logger.warning("%d of the cut's effects are left out; their shots play plainly", left_out)
    settings.unit_lengths = lengths
    _certify(settings, clips, film)
    return film, extra


def _certify(
    settings: AssemblySettings, clips: Sequence[AssemblyClip], film: Sequence[AssemblyClip]
) -> None:
    """Hold the title pass to the clips as they are now, as it held the cut to its own."""
    intervals = settings.certified_content_intervals
    made = [clip for clip in film if clip not in clips]
    for clip in made:
        for asset_id in {clip.asset_id} | _ids(clip):
            intervals.pop(asset_id, None)
        intervals[clip.asset_id] = (clip.input_seek, clip.input_seek + clip.duration)


def _drawn(
    params: GenerationParams,
    plan: DynamicPlan,
    clips: list[AssemblyClip],
    lengths: UnitLengths,
    stills: StillLengths,
) -> tuple[list[AssemblyClip], float, int]:
    shots = [
        (shot, tuple(cell.asset_id for cell in clip.cells))
        for clip in clips
        for shot in (clip.cells or (clip,))
    ]
    left_out = 0
    done: dict[tuple[tuple[str, ...], float], AssemblyClip] = {}
    while True:
        film = _fitted(params, plan, shots)
        left_out += film.left_out
        failed = _draw_units(film, plan.beat_seconds, clips, lengths, done)
        if not failed:
            break
        left_out += len(failed)
        # The others stay as they were drawn; the photos around them settle again.
        stand = tuple(row.unit for row in film.effects if row.unit not in failed)
        plan = replace(plan, units=stand, lengths={})
    result, unchanged = _in_place(film, clips, done, stills)
    if film.extra + unchanged > film.most_extra + ROUNDING:
        raise ValueError("The photos beside the effects could not be made shorter")
    return result, film.extra + unchanged, left_out


def _draw_units(
    film: FittedFilm,
    beat_seconds: float,
    clips: list[AssemblyClip],
    lengths: UnitLengths,
    done: dict[tuple[tuple[str, ...], float], AssemblyClip],
) -> list[Unit]:
    """Draw what isn't drawn yet, and return the units that couldn't be."""
    failed = []
    for row in film.effects:
        if row.unit.kind == JOIN or (row.shots, row.seconds) in done:
            continue
        members = tuple(clip for clip in clips if _ids(clip) & set(row.shots))
        try:
            done[row.shots, row.seconds] = lengths.draw(
                row.unit, members, row.seconds, _moments(row, beat_seconds)
            )
        except Exception:  # WHY: a unit that can't be drawn plays its own shots; the others stand
            logger.debug("A unit of the dynamic plan could not be drawn", exc_info=True)
            failed.append(row.unit)
    return failed


def _ids(clip: AssemblyClip) -> set[str]:
    return {cell.asset_id for cell in clip.cells} or {clip.asset_id}


def _in_place(
    film: FittedFilm,
    clips: list[AssemblyClip],
    done: Mapping[tuple[tuple[str, ...], float], AssemblyClip],
    stills: StillLengths,
) -> tuple[list[AssemblyClip], float]:
    """The film's clips: drawn units for their shots, photos at their new lengths, joins noted.

    With them, the seconds it runs over (or under) because a photo kept its own length.
    """
    joins = {row.unit.chosen[0]: row.unit for row in film.effects if row.unit.kind == JOIN}
    drawn = {row.shots[0]: row for row in film.effects if row.unit.kind != JOIN}
    inside = {key for row in drawn.values() for key in row.shots}
    result, unchanged = [], 0.0
    for clip in clips:
        ids = _ids(clip)
        if first := next((key for key in ids if key in drawn), None):
            row = drawn[first]
            clip, ids = done[row.shots, row.seconds], set(row.shots)
        elif ids & inside:
            continue
        elif (seconds := film.lengths.get(clip.asset_id)) is not None:
            if stills.can(clip):
                clip = drawn_at_length(stills, clip, replace(clip, duration=seconds))
            unchanged += clip.duration - seconds
        if join := next((joins[key] for key in ids if key in joins), None):
            clip = replace(clip, outgoing_transition=join.effect)
        result.append(clip)
    return result, unchanged
