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
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from itertools import groupby, pairwise
from pathlib import Path
from typing import TYPE_CHECKING, Any

from immich_memories.analysis.clips.budget import still_floor
from immich_memories.analysis.dynamic.cost import draws_slowly
from immich_memories.analysis.dynamic.cut import (
    CutShot,
    SettledCut,
    join_overlaps,
    longest_photo,
)
from immich_memories.analysis.dynamic.fit import FittedFilm, OnScreen, Refused, fit_units
from immich_memories.analysis.dynamic.rules import wall_clock, whole_need
from immich_memories.analysis.dynamic.saved import read_dynamic_plan
from immich_memories.analysis.dynamic.step import allowed
from immich_memories.analysis.dynamic.timing import ROUNDING
from immich_memories.analysis.dynamic.units import GROUP, JOIN, RUN, DynamicPlan, Unit
from immich_memories.generate_extra_pictures import PictureFile, picture_files
from immich_memories.generate_face_run import draw_face_run
from immich_memories.generate_groups import draw_group
from immich_memories.generate_moved_windows import can_meet, with_moved_windows
from immich_memories.processing.beat_layout import drawn_at_length
from immich_memories.processing.drawn_file import CannotDraw, check_plays
from immich_memories.processing.drawn_joins import CARRY_ON, DRAWN_JOINS, DrawnJoin
from immich_memories.processing.face_run import FACE_RUN
from immich_memories.processing.group_grids import KINDS
from immich_memories.processing.join_policy import clip_facts
from immich_memories.processing.timeline_preview import cards_before
from immich_memories.processing.unit_moments import UnitMoments

if TYPE_CHECKING:
    from immich_memories.generate import GenerationParams
    from immich_memories.processing.assembly_config import (
        AssemblyClip,
        AssemblySettings,
        TitleScreenSettings,
    )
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


class SourceMissing(Exception):
    """A drawer raises this for pictures it can't get: the unit is asked for again without them,
    in its layout for fewer pictures, or left out when it has none. `why` goes in the log."""

    def __init__(self, *asset_ids: str, why: str = "can't be fetched") -> None:
        super().__init__(f"One of its pictures {why}")
        self.asset_ids = frozenset(asset_ids)


# Draws a unit from the clips it stands for (none for a unit of extra pictures) and returns the
# one clip that plays instead, never longer than asked. It is called again when the music's beat
# changes the unit's length.
Drawer = Callable[[UnitToDraw, "Sequence[AssemblyClip]", Studio], "AssemblyClip"]

# What this version can draw, by effect name, and the joins it can play. A join's effect is one of
# `drawn_joins`, which the assembler draws from the clip before it.
_DRAWERS: Mapping[str, Drawer] = {**dict.fromkeys(KINDS, draw_group), FACE_RUN: draw_face_run}
_JOINS: frozenset[str] = DRAWN_JOINS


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
    wanted = [unit for unit in plan.units if allowed(effects, unit)]
    units = [unit for unit in wanted if unit.effect in (_JOINS if unit.kind == JOIN else _DRAWERS)]
    if len(units) < len(wanted):
        logger.info(
            "%d of the cut's effects are not ones this version draws", len(wanted) - len(units)
        )
    units = [unit for unit in units if unit.effect != CARRY_ON or can_meet(params, unit)]
    # The kept lengths were settled for every unit; with fewer they are worked out again.
    lengths = plan.lengths if len(units) == len(plan.units) else {}
    return replace(plan, units=tuple(units), lengths=lengths) if units else None


def where_videos_meet(params: GenerationParams) -> GenerationParams:
    """The render with the videos of its joins at the moments the plan found for them."""
    try:
        plan = _usable_plan(params)
        return params if plan is None else with_moved_windows(params, plan.units)
    except Exception:  # WHY: an effect that can't be read costs the film nothing but itself
        logger.debug("Dynamic plan unusable", exc_info=True)
        return params


def _fitted(
    params: GenerationParams,
    plan: DynamicPlan,
    shots: Sequence[tuple[AssemblyClip, tuple[str, ...]]],
    titles: TitleScreenSettings | None,
    departed: Iterable[str] = (),
) -> FittedFilm:
    """The plan over these shots, each with the ones it shares a screen with."""
    assert params.editorial_render_timing is not None  # noqa: S101
    policy = params.editorial_render_timing["policy"]
    fade = policy["transition_duration"]
    overlaps = join_overlaps([clip_facts(shot) for shot, _ in shots], policy["transition"], fade)
    # A shared screen is one clip to the card planner, under its first shot.
    behind = _behind_another(shots)
    cards = cards_before([shot for shot, _ in shots if shot.asset_id not in behind], titles)
    photo = params.config.photos.duration
    cut = SettledCut(
        tuple(
            CutShot(
                shot.asset_id,
                shot.duration,
                moving=not shot.is_photo,
                slot=slot if len(slot) > 1 else (),
                overlap_after=overlap,
                # As its joins read it: a rendered photo has its capture time in `date` alone.
                taken_at=wall_clock(clip_facts(shot).taken_at),
                place=clip_facts(shot).place,
                card=cards.get(shot.asset_id),
            )
            for (shot, slot), overlap in zip(shots, overlaps, strict=True)
        ),
        longest_photo(photo),
        still_floor(photo),
        overlap_of_one_more=fade if policy["transition"] == "crossfade" else 0.0,
    )
    gone = {*params.departed_sources, *departed}

    def fit(units: Sequence[Unit]) -> FittedFilm:
        return fit_units(cut, units, plan.beat_seconds, gone, plan.lengths or None)

    def keeps_the_cards(film: FittedFilm) -> bool:
        return _cards_with(film, shots, titles) == cards

    film = fit(plan.units)
    if keeps_the_cards(film):
        return film
    # WHY: a trip's cards follow from every place before them, so a group that shows only its
    # first shot's place can move one further on. Such a group goes, the others stay.
    units = [unit for unit in plan.units if keeps_the_cards(fit([unit]))]
    film = fit(units)
    if not keeps_the_cards(film):
        units = []
        film = fit(units)
    moves = [(unit, "It would move one of the film's cards") for unit in plan.units]
    return replace(film, refused=(*film.refused, *(row for row in moves if row[0] not in units)))


def _behind_another(shots: Sequence[tuple[AssemblyClip, tuple[str, ...]]]) -> set[str]:
    """The shots that share the screen of the one before them."""
    return {shot.asset_id for (_, before), (shot, slot) in pairwise(shots) if slot == before != ()}


def _cards_with(
    film: FittedFilm,
    shots: Sequence[tuple[AssemblyClip, tuple[str, ...]]],
    titles: TitleScreenSettings | None,
) -> dict[str, str]:
    """The cards of the film with its units in place, by the shot of the cut each one opens."""
    clips = {shot.asset_id: shot for shot, _ in shots}
    behind = _behind_another(shots)
    rows = [
        row
        for row in film.sequence
        if row.unit.kind != JOIN and not (row.shots and row.shots[0] in behind)
    ]
    cards = cards_before([replace(clips[r.near], asset_id=r.unit.key) for r in rows], titles)
    opened, waiting = {}, None
    for row in rows:
        waiting = cards.get(row.unit.key, waiting)
        if row.shots and waiting is not None:
            opened[row.shots[0]], waiting = waiting, None
    return opened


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
    from immich_memories.generate_settings import build_title_settings
    from immich_memories.generate_shot_layout import shot_layout
    from immich_memories.processing.editorial_timing import read_editorial_timeline
    from immich_memories.processing.planned_clips import planned_clips

    rows = {row["asset_id"]: row for row in cut["plan"]["clips"]}
    layout = params.shot_layout or shot_layout(params)
    slot_of = {key: slot.asset_ids for slot in layout.slots for key in slot.asset_ids}
    clips = planned_clips(params, list(rows.values()), directory)
    timed = replace(params, timeline_plan=read_editorial_timeline(cut["timing"]))
    titles = build_title_settings(timed, timed.config, clips)
    shots = [(clip, slot_of.get(clip.asset_id, ())) for clip in clips]
    film = _fitted(params, plan, shots, titles)
    laid_out = []
    for screen in film.sequence:
        if screen.unit.kind == JOIN:
            continue
        near = rows[screen.near]
        seconds = film.lengths.get(screen.near, screen.seconds) if screen.shots else screen.seconds
        row = near | {"end": near["start"] + seconds}
        if screen.unit.kind in {GROUP, RUN}:
            row["members"] = [rows[key] for key in screen.shots]
        if not screen.shots:
            row |= {"asset_id": screen.unit.key, "near": screen.near, "render_mode": "still"}
        laid_out.append(row)
    changed = {"clips": laid_out, "extra_seconds": film.extra}
    if "shared_slots" in cut["plan"]:
        left = {row["asset_id"] for row in laid_out}
        changed["shared_slots"] = [
            slot for slot in cut["plan"]["shared_slots"] if set(slot) <= left
        ]
    return cut | {"plan": cut["plan"] | changed}


@dataclass(frozen=True, slots=True)
class _Source:
    """What a unit is drawn from: the clips it stands for, and the one it is dated like."""

    unit: Unit
    clips: tuple[AssemblyClip, ...]
    near: AssemblyClip


@dataclass
class UnitLengths:
    """The film's drawn units, drawn again at the length and moments the beat gave them."""

    studio: Studio
    drawers: Mapping[str, Drawer]
    units: dict[str, _Source] = field(default_factory=dict)
    # The keys of the units the film was given, and every file one was drawn to.
    in_film: frozenset[str] = frozenset()
    files: set[Path] = field(default_factory=set)

    def can(self, clip: AssemblyClip) -> bool:
        return clip.asset_id in self.units

    def not_shown(self, clips: Sequence[AssemblyClip]) -> int:
        """How many of the film's units none of ``clips`` plays the drawing of."""
        return len(self.in_film - {clip.asset_id for clip in clips if clip.path in self.files})

    def __call__(self, clip: AssemblyClip) -> AssemblyClip | None:
        assert clip.moments is not None  # noqa: S101
        try:
            return self.draw(self.units[clip.asset_id], clip.duration, clip.moments)
        except Exception:  # WHY: the one drawn for the plan is still there to play
            logger.debug("A unit could not be drawn at its beat length", exc_info=True)
            return None

    def draw(self, source: _Source, seconds: float, moments: UnitMoments) -> AssemblyClip:
        """The unit's one clip, under its own key. Raises when it can't be drawn or played."""
        unit, clips = source.unit, source.clips
        at = iter(moments.at)
        enters = tuple(None if row.enters is None else next(at) for row in unit.pictures)
        asked = UnitToDraw(unit, seconds, enters, next(at, None))
        drawn = self.drawers[unit.effect or ""](asked, clips, self.studio)
        if not 0 < drawn.duration <= seconds + ROUNDING:
            raise CannotDraw("A drawn unit is empty or longer than planned")
        check_plays(drawn.path, drawn.duration)
        self.units[unit.key] = source
        self.files.add(drawn.path)
        shots = tuple(shot for clip in clips for shot in (clip.cells or (clip,)))
        near = source.near
        return replace(
            drawn,
            asset_id=unit.key,
            moments=moments,
            # The chapter cards and the captions read these: they are the film's, not the drawer's.
            date=near.date,
            captured_at=near.captured_at,
            latitude=near.latitude,
            longitude=near.longitude,
            location_name=near.location_name,
            input_seek=0.0,
            # A video in slow motion needs less of its source for the same time on screen.
            tail_reach=near.tail_reach / (unit.speed or 1.0) if clips else 0.0,
            is_photo=all(shot.is_photo for shot in shots),
            cells=shots if len(shots) > 1 else (),
            slot_timing=None,
            instead=clips,
            extra=not clips,
            outgoing_transition=clips[-1].outgoing_transition if clips else None,
        )


def _moments(row: OnScreen) -> UnitMoments:
    unit = row.unit
    if unit.kind not in {GROUP, RUN}:
        return UnitMoments(least_seconds=row.least)
    planned = [*(picture.enters for picture in unit.pictures), unit.leaves]
    return UnitMoments(
        whole_need(unit).comfortable, tuple(at for at in planned if at is not None), row.least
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
        if draws_slowly(params.config, {unit.effect for unit in plan.units}):
            logger.warning(
                "This film has heavy effects and no graphics chip to draw them: it takes long"
            )
        extras = [key for unit in plan.units for key in unit.extra]
        pictures = picture_files(params, extras, directory)
        gone = tuple(key for key in extras if key not in pictures)
        params = replace(params, departed_sources=(*params.departed_sources, *gone))
        lengths = UnitLengths(Studio(params, settings, drawings, pictures), _DRAWERS)
        film, extra, refused = _drawn(params, plan, clips, lengths, stills)
    except Exception as error:  # WHY: an effect that can't be read costs only itself
        logger.warning(
            "The cut's effects could not be used; it renders without them: %s", _why(error)
        )
        logger.debug("Dynamic plan unusable", exc_info=True)
        return clips, 0.0
    for unit, why in refused:
        logger.warning("The film's %s effect is left out: %s", unit.effect, why)
    lengths.in_film = frozenset(clip.asset_id for clip in film if clip.moments is not None)
    settings.unit_lengths = lengths
    _certify(settings, clips, film)
    return film, extra


def _why(error: Exception) -> str:
    """What the log may say of a fault: other people's words can hold a file's name."""
    return str(error) if isinstance(error, CannotDraw | SourceMissing) else type(error).__name__


def _certify(
    settings: AssemblySettings, clips: Sequence[AssemblyClip], film: Sequence[AssemblyClip]
) -> None:
    """Hold the title pass to the clips as they are now, as it held the cut to its own."""
    intervals = settings.certified_content_intervals
    made = [clip for clip in film if clip not in clips]
    for clip in made:
        for asset_id in {clip.asset_id} | _ids(clip):
            intervals.pop(asset_id, None)
    for clip in made:
        intervals[clip.asset_id] = (clip.input_seek, clip.input_seek + clip.duration)


# A unit as it was drawn: what it shows, and how long.
_Drawing = tuple[tuple[str, ...], float]


def _drawing(row: OnScreen) -> _Drawing:
    return tuple(picture.asset_id for picture in row.unit.pictures), row.seconds


def _drawn(
    params: GenerationParams,
    plan: DynamicPlan,
    clips: list[AssemblyClip],
    lengths: UnitLengths,
    stills: StillLengths,
) -> tuple[list[AssemblyClip], float, list[Refused]]:
    shots = [
        (shot, tuple(cell.asset_id for cell in clip.cells))
        for clip in clips
        for shot in (clip.cells or (clip,))
    ]
    titles = lengths.studio.settings.title_screens
    refused, missing, losses = list[Refused](), set[str](), list[Refused]()
    done: dict[_Drawing, AssemblyClip] = {}
    while True:
        film = _fitted(params, plan, shots, titles, missing)
        failed, lost = _draw_units(film, clips, lengths, done)
        # A group too small for a layout after a loss is left out for what it lost.
        refused += [
            (unit, next((loss for other, loss in losses if other == unit), why))
            for unit, why in film.refused
        ]
        refused += failed
        if not failed and not lost:
            break
        missing |= {key for _, error in lost for key in error.asset_ids}
        losses += [(unit, _why(error)) for unit, error in lost]
        # The others stay as they were drawn; the photos around them settle again.
        gone = [unit for unit, _ in failed]
        stand = tuple(row.unit for row in film.effects if row.unit not in gone)
        plan = replace(plan, units=stand, lengths={})
    result, unchanged = _in_place(film, clips, done, stills)
    if film.extra + unchanged > film.most_extra + ROUNDING:
        raise CannotDraw("The photos beside the effects could not be made shorter")
    return result, film.extra + unchanged, refused


def _draw_units(
    film: FittedFilm,
    clips: list[AssemblyClip],
    lengths: UnitLengths,
    done: dict[_Drawing, AssemblyClip],
) -> tuple[list[Refused], list[tuple[Unit, SourceMissing]]]:
    """Draw what isn't drawn yet. Returns the units that couldn't be, each with why, and
    the ones to ask again without the extra pictures they turned out to miss."""
    clip_of = {key: clip for clip in clips for key in _ids(clip)}
    failed, lost = list[Refused](), list[tuple[Unit, SourceMissing]]()
    for row in film.effects:
        if row.unit.kind == JOIN or _drawing(row) in done:
            continue
        members = tuple(clip for clip, _ in groupby(clip_of[key] for key in row.shots))
        source = _Source(row.unit, members, clip_of[row.near])
        try:
            done[_drawing(row)] = lengths.draw(source, row.seconds, _moments(row))
        except SourceMissing as error:
            if error.asset_ids & set(row.unit.extra):
                lost.append((row.unit, error))
            else:
                failed.append((row.unit, _why(error)))
        except Exception as error:  # WHY: its own shots play instead; the other units stand
            logger.debug("A unit of the dynamic plan could not be drawn", exc_info=True)
            failed.append((row.unit, _why(error)))
    return failed, lost


def _ids(clip: AssemblyClip) -> set[str]:
    return {cell.asset_id for cell in clip.cells} or {clip.asset_id}


def _join(unit: Unit) -> DrawnJoin:
    _, into = unit.chosen
    return DrawnJoin(unit.effect or "", into, unit.options)


def _in_place(
    film: FittedFilm,
    clips: list[AssemblyClip],
    done: Mapping[_Drawing, AssemblyClip],
    stills: StillLengths,
) -> tuple[list[AssemblyClip], float]:
    """The film's clips: drawn units for their shots, photos at their new lengths, joins noted.

    With them, the seconds it runs over (or under) because a photo kept its own length.
    """
    clip_of = {key: clip for clip in clips for key in _ids(clip)}
    drawn = {row.unit.key for row in film.effects if row.unit.kind != JOIN}
    result: list[AssemblyClip] = []
    unchanged = 0.0
    for before, row in pairwise([None, *film.sequence]):
        assert row is not None  # noqa: S101
        if row.unit.kind == JOIN:
            result[-1] = replace(result[-1], drawn_join=_join(row.unit))
            continue
        if row.unit.key in drawn:
            result.append(done[_drawing(row)])
            continue
        clip = clip_of[row.near]
        if before is not None and set(before.shots) & _ids(clip):
            continue  # the other half of a shared screen
        if (seconds := film.lengths.get(clip.asset_id)) is not None:
            if stills.can(clip):
                clip = drawn_at_length(stills, clip, replace(clip, duration=seconds))
            unchanged += clip.duration - seconds
        result.append(clip)
    return result, unchanged
