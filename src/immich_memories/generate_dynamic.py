"""The render's side of the dynamic plan: which of a cut's units it draws, where, and how long.

A render replays the plan the cut kept and never makes a new one, less what the settings have
switched off since. Units are found by asset id and checked again against the shots that
really reached assembly: merged shared screens, lost sources and the owner's edits included.
What doesn't fit any more is left out alone.

The music is made before the film is drawn, for the film the plan makes (`planned_units`).
With no plan, one that can't be trusted, or a render worker that draws no effects, the film is
its plain shots, and so is the one the music is made for.

A render worker draws the same plan with this same code and says what became of it
(`DrawnEffects`); the app lays that out again to know which film to expect (`cut_as_drawn`).
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import partial
from itertools import groupby, pairwise
from pathlib import Path
from typing import TYPE_CHECKING, Any

from immich_memories.analysis.clips.budget import still_floor
from immich_memories.analysis.dynamic.cost import (
    CHAIN,
    LIVE_HOLD,
    PARALLAX,
    allowed,
    can_tilt_map,
    draws_slowly,
    is_4k,
)
from immich_memories.analysis.dynamic.cut import (
    CutShot,
    SettledCut,
    join_overlaps,
    longest_photo,
)
from immich_memories.analysis.dynamic.fit import FittedFilm, OnScreen, Refused, fit_units
from immich_memories.analysis.dynamic.passages import group_again, in_place
from immich_memories.analysis.dynamic.render_budget import units_for_replay
from immich_memories.analysis.dynamic.rules import wall_clock, whole_need
from immich_memories.analysis.dynamic.timing import ROUNDING
from immich_memories.analysis.dynamic.units import GROUP, JOIN, PASSAGE, RUN, DynamicPlan, Unit
from immich_memories.generate_canvas import resolve_generation_canvas
from immich_memories.generate_chain import at_tempo, draw_chain
from immich_memories.generate_extra_pictures import (
    PictureFile,
    picture_files,
    vetted_pictures,
)
from immich_memories.generate_face_run import draw_face_run
from immich_memories.generate_film_effects import DrawnEffects, plan_of, standing_photos
from immich_memories.generate_groups import draw_group
from immich_memories.generate_live_hold import draw_live_hold
from immich_memories.generate_moved_windows import can_meet, with_moved_windows
from immich_memories.generate_parallax import draw_parallax
from immich_memories.generate_route_map import draw_route_map, with_ground_for_all
from immich_memories.generate_speed_ramp import draw_speed_ramp
from immich_memories.operational_warnings import EFFECT_LEFT_OUT, render_warning
from immich_memories.operational_warnings import coded as coded_warning
from immich_memories.processing.beat_layout import drawn_at_length
from immich_memories.processing.drawn_file import CannotDraw, check_plays
from immich_memories.processing.drawn_joins import CARRY_ON, DRAWN_JOINS, OPENING, DrawnJoin
from immich_memories.processing.editorial_timing import read_editorial_timeline
from immich_memories.processing.face_run import FACE_RUN
from immich_memories.processing.group_grids import KINDS, frame_of
from immich_memories.processing.join_policy import CUT, clip_facts
from immich_memories.processing.render_worker_abilities import draws_effects, worker_abilities
from immich_memories.processing.speed_ramp import SPEED_RAMP
from immich_memories.processing.timeline_preview import cards_before
from immich_memories.processing.unit_moments import UnitMoments
from immich_memories.progress_text import Stage, coded
from immich_memories.route_map.names import ROUTE_ABOVE, ROUTE_TILTED

if TYPE_CHECKING:
    from immich_memories.generate import GenerationParams
    from immich_memories.processing.assembly_config import (
        AssemblyClip,
        AssemblySettings,
        TitleScreenSettings,
    )
    from immich_memories.processing.beat_cuts import StillLengths
    from immich_memories.route_map.country import Country

logger = logging.getLogger(__name__)


# Where drawers write: a run's own scratch, cleared with it (`generate_clips`).
DRAWINGS_DIR = ".dynamic"


@dataclass(frozen=True, slots=True)
class UnitToDraw:
    """A unit for its drawer: how long it lasts, and when each picture enters and all leave.

    `enters` follows `unit.pictures`, None for a picture with no moment of its own. All are
    seconds from the unit's first frame, already on the song's beats when there are any.
    `sketch` says that the unit is drawn once more when the song's beat has settled its length: a
    slow drawer may give one picture held that long for now, and says so on its clip.
    """

    unit: Unit
    seconds: float
    enters: tuple[float | None, ...]
    leaves: float | None
    sketch: bool = False


@dataclass(frozen=True, slots=True)
class Studio:
    """What a drawer may use, and the folder it writes to. `settings` has the canvas, and the
    song's beats once known. `pictures` has the file of every extra picture a unit names."""

    params: GenerationParams
    settings: AssemblySettings
    directory: Path
    pictures: Mapping[str, PictureFile]
    # What the place of each of the film's shots is called, where anybody knows.
    names: Mapping[str, str] = field(default_factory=dict, repr=False)
    # The ground of the map that comes back, one at the most, from its first piece to its last.
    ground: dict[str, Country] = field(default_factory=dict, repr=False)
    # Selected, prepared windows, including clips that share a screen earlier in the film.
    motion: Mapping[str, AssemblyClip] = field(default_factory=dict, repr=False)


class SourceMissing(Exception):
    """A drawer raises this for pictures it can't get: the unit is asked for again without them,
    in its layout for fewer pictures, or left out when it has none. `why` goes in the log."""

    def __init__(self, *asset_ids: str, why: str = "can't be fetched") -> None:
        super().__init__(f"One of its pictures {why}")
        self.asset_ids = frozenset(asset_ids)


# Draws a unit from the clips it stands for (none for a passage or a unit of extra pictures) and
# returns the one clip that plays instead, never longer than asked. It is called again when the
# music's beat changes the unit's length.
Drawer = Callable[[UnitToDraw, "Sequence[AssemblyClip]", Studio], "AssemblyClip"]

# What this version can draw, by effect name, and the joins it can play. A join's effect is one of
# `drawn_joins`, which the assembler draws from the clip before it.
_DRAWERS: Mapping[str, Drawer] = {
    **dict.fromkeys(KINDS, draw_group),
    FACE_RUN: draw_face_run,
    ROUTE_TILTED: draw_route_map,
    ROUTE_ABOVE: draw_route_map,
    SPEED_RAMP: draw_speed_ramp,
    LIVE_HOLD: draw_live_hold,
    PARALLAX: draw_parallax,
    CHAIN: draw_chain,
}
_JOINS: frozenset[str] = DRAWN_JOINS


def drawn_effects() -> frozenset[str]:
    """Every effect this version can draw, for a render worker to say."""
    return frozenset(_DRAWERS) | _JOINS


def _canvas(params: GenerationParams) -> tuple[int, int]:
    canvas = resolve_generation_canvas(params)
    return canvas.width, canvas.height


def _changes_cut(plan: DynamicPlan) -> bool:
    return bool(plan.units or plan.lengths)


def _map_view(params: GenerationParams, units: list[Unit]) -> list[Unit]:
    """Keep the saved stops and timing when the new renderer can only look straight down."""
    if not any(unit.effect == ROUTE_TILTED for unit in units) or can_tilt_map(params.config):
        return units
    if params.film_effects is not None:
        # A worker whose GPU failed after planning can only omit units from the request.
        return [unit for unit in units if unit.effect != ROUTE_TILTED]
    return [
        replace(unit, effect=ROUTE_ABOVE) if unit.effect == ROUTE_TILTED else unit for unit in units
    ]


def usable_plan(params: GenerationParams) -> DynamicPlan | None:
    """The cut's plan with the units and photo lengths this render can use.

    Raises when the plan can't be read.
    """
    render = params.config.render
    if not draws_effects(params.config) or params.editorial_render_timing is None:
        return None
    plan = plan_of(params)
    if plan is None:
        return None
    wanted = units_for_replay(params.config, _canvas(params), plan.units)
    wanted = _map_view(params, wanted)
    units = [unit for unit in wanted if unit.effect in (_JOINS if unit.kind == JOIN else _DRAWERS)]
    if render.enabled:
        units = [unit for unit in units if worker_abilities(render).draws(unit.effect)]
    if len(units) < len(wanted):
        logger.info(
            "%d of the cut's effects are not ones %s draws",
            len(wanted) - len(units),
            "the render worker" if render.enabled else "this version",
        )
    units = [unit for unit in units if unit.effect != CARRY_ON or can_meet(params, unit)]
    # Keep the cut's photo lengths when the song is faster. If it is slower, fit_units
    # checks whether they still pay for the chain before settling them again.
    timed = tuple(at_tempo(unit, params.beat_period, plan.beat_seconds) for unit in units)
    lengths = plan.lengths if len(units) == len(plan.units) else {}
    usable = replace(plan, units=timed, lengths=lengths)
    return usable if _changes_cut(usable) else None


def ready_for_its_joins(params: GenerationParams) -> GenerationParams:
    """The render with the pictures of its joins as the plan needs them: the videos at the moments
    it found, and each photo the film goes through cropped around its opening."""
    try:
        plan = usable_plan(params)
        if plan is None:
            return params
        return replace(with_moved_windows(params, plan.units), openings=_openings(plan.units))
    except Exception:  # WHY: an effect that can't be read costs the film nothing but itself
        logger.debug("Dynamic plan unusable", exc_info=True)
        return params


def _with_passages(
    clips: Sequence[AssemblyClip], plan: DynamicPlan
) -> tuple[list[AssemblyClip], DynamicPlan]:
    """The film's clips with the plan's passages in place, and the plan without the passages that
    have no group left or no longer fit. Shots that moved are dated and placed like the shot they
    now stand beside, so no card opens for them. No shot of a passage says its day, and its place
    only where all of them are from there."""
    placed = list(clips)
    stand = []
    drawn = _have_groups(plan.units)
    for passage in plan.passages:
        by_id = {clip.asset_id: clip for clip in placed}
        order = in_place([clip.asset_id for clip in placed], passage)
        if order is None or not drawn & set(passage.shots):
            continue
        last = by_id[[key for key in order if key in passage.shots][-1]]
        moved = set(passage.shots) - {last.asset_id}
        places = {by_id[key].location_name for key in order if key in passage.shots}
        unplaced = len(places) > 1 or None in places
        for key in order:
            if key in passage.shots:
                by_id[key] = replace(by_id[key], undated=True, unplaced=unplaced)
        placed = [_beside(by_id[key], last) if key in moved else by_id[key] for key in order]
        stand.append(passage)
    return placed, replace(plan, passages=tuple(stand))


def _have_groups(units: Iterable[Unit]) -> set[str]:
    """The shots that are in a group, or have one of extra pictures standing beside them."""
    groups = [unit for unit in units if unit.kind not in {JOIN, PASSAGE}]
    return {key for unit in groups for key in (*unit.chosen, unit.anchor) if key is not None}


def _beside(clip: AssemblyClip, last: AssemblyClip) -> AssemblyClip:
    """A shot that moved, as far as cards, maps and joins go: where and when `last` is."""
    return replace(
        clip,
        date=last.date,
        captured_at=last.captured_at,
        latitude=last.latitude,
        longitude=last.longitude,
        location_name=last.location_name,
    )


def _without_empty_passages(plan: DynamicPlan, film: FittedFilm) -> DynamicPlan | None:
    """The plan less the passages whose groups the film refused; None when all of them stand."""
    shown = _have_groups([row.unit for row in film.effects])
    stand = tuple(passage for passage in plan.passages if shown & set(passage.shots))
    if stand == plan.passages:
        return None
    units = tuple(row.unit for row in film.effects)
    return replace(plan, passages=stand, units=units, lengths={})


def _openings(units: Iterable[Unit]) -> dict[str, tuple[float, float, float, float]]:
    """How far the opening in each photo the film goes through reaches, in shares of the photo."""
    found = {}
    for unit in units:
        if unit.effect != OPENING:
            continue
        try:
            across, down = zip(*unit.options["outline"], strict=True)
            reach = min(across), min(down), max(across), max(down)
            left, top, right, bottom = (float(at) for at in reach)
        except (KeyError, TypeError, ValueError):  # WHY: read from a file, which may be damaged
            logger.debug("An opening has no outline that can be read")
            continue
        found[unit.pictures[0].asset_id] = left, top, right, bottom
    return found


def _fitted(
    params: GenerationParams,
    plan: DynamicPlan,
    shots: Sequence[tuple[AssemblyClip, tuple[str, ...]]],
    titles: TitleScreenSettings | None,
    departed: Iterable[str] = (),
    lasts: float | None = None,
) -> FittedFilm:
    """The plan over these shots, each with the ones it shares a screen with. `lasts` is how far
    past its cut the film was planned to run (`fit_units`)."""
    assert params.editorial_render_timing is not None  # noqa: S101
    policy = params.editorial_render_timing["policy"]
    fade = policy["transition_duration"]
    overlaps = join_overlaps([clip_facts(shot) for shot, _ in shots], policy["transition"], fade)
    # A shared screen is one clip to the card planner, under its first shot.
    behind = _behind_another(shots)
    cards = cards_before([shot for shot, _ in shots if shot.asset_id not in behind], titles)
    photo = plan.photo_seconds or params.config.photos.duration
    timeline = read_editorial_timeline(params.editorial_render_timing)
    can_stand = standing_photos(params)
    cut = SettledCut(
        tuple(
            CutShot(
                shot.asset_id,
                shot.duration,
                moving=not shot.is_photo,
                can_stand=shot.asset_id in can_stand,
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
        allowed_seconds=timeline.shots_on_screen,
        target_seconds=timeline.target_duration,
        may_grow=plan.may_grow,
    )
    gone = {*params.departed_sources, *departed}

    def fit(units: Sequence[Unit]) -> FittedFilm:
        return fit_units(cut, units, plan.beat_seconds, gone, plan.lengths or None, lasts=lasts)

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
        plan = usable_plan(params)
        return cut if plan is None else _cut_with_units(params, plan, cut, directory)
    except Exception:  # WHY: the render meets the same plan again, and says what is wrong
        logger.debug("The dynamic plan could not be laid out", exc_info=True)
        return cut


def cut_as_drawn(
    params: GenerationParams, drawn: DrawnEffects, cut: dict[str, Any], directory: Path
) -> dict[str, Any]:
    """The cut as a film that was drawn plays it, laid out from the shots and the units it had."""
    if not _changes_cut(drawn.plan):
        return cut
    return _cut_with_units(params, drawn.plan, cut, directory, drawn)


def _cut_with_units(
    params: GenerationParams,
    plan: DynamicPlan,
    cut: dict[str, Any],
    directory: Path,
    drawn: DrawnEffects | None = None,
) -> dict[str, Any]:
    from immich_memories.generate_render import anonymized_params
    from immich_memories.generate_settings import build_title_settings
    from immich_memories.generate_shot_layout import shot_layout
    from immich_memories.processing.planned_clips import planned_clips

    rows = {row["asset_id"]: row for row in cut["plan"]["clips"]}
    layout = params.shot_layout or shot_layout(params)
    slot_of = {key: slot.asset_ids for slot in layout.slots for key in slot.asset_ids}
    clips = planned_clips(params, list(rows.values()), directory)
    timed = replace(params, timeline_plan=read_editorial_timeline(cut["timing"]))
    if drawn is not None:
        # As they were when the units were fitted to them, a moment longer or shorter than planned.
        clips = list(drawn.shots)
        rows = {clip.asset_id: _as_prepared(rows[clip.asset_id], clip) for clip in clips}
        timed = anonymized_params(timed) if params.privacy_mode else timed
    cut_clips = clips
    titles = build_title_settings(timed, timed.config, clips)
    while True:
        clips, plan = _with_passages(cut_clips, plan)
        shots = [(clip, slot_of.get(clip.asset_id, ())) for clip in clips]
        gone, lasts = (drawn.gone, drawn.lasts) if drawn else ((), None)
        film = _fitted(params, plan, shots, titles, gone, lasts)
        fewer = _without_empty_passages(plan, film)
        if fewer is None:
            break
        plan = fewer
    laid_out = _dated(_laid_out(film, rows, drawn), plan, rows)
    extra = film.extra
    if drawn is not None:
        extra += _seconds(laid_out) - _seconds(_laid_out(film, rows))
    changed = {"clips": laid_out, "extra_seconds": extra}
    if "shared_slots" in cut["plan"]:
        left = {row["asset_id"] for row in laid_out}
        changed["shared_slots"] = [
            slot for slot in cut["plan"]["shared_slots"] if set(slot) <= left
        ]
    return cut | {"plan": cut["plan"] | changed}


def _dated(
    laid_out: list[dict[str, Any]], plan: DynamicPlan, rows: Mapping[str, dict[str, Any]]
) -> list[dict[str, Any]]:
    """The film's rows, where cards read a shot that moved like the one it now stands beside."""
    for passage in plan.passages:
        beside = {"dated_like": [key for key in rows if key in passage.shots][-1]}
        laid_out = [row | beside if row["asset_id"] in passage.shots else row for row in laid_out]
    return laid_out


def _as_prepared(row: dict[str, Any], clip: AssemblyClip) -> dict[str, Any]:
    still = {"render_mode": "still"} if clip.is_photo else {}
    return row | {"end": row["start"] + clip.duration} | still


def _seconds(rows: Iterable[Mapping[str, Any]]) -> float:
    return sum(row["end"] - row["start"] for row in rows)


def _laid_out(
    film: FittedFilm, rows: Mapping[str, dict[str, Any]], drawn: DrawnEffects | None = None
) -> list[dict[str, Any]]:
    """The film's rows as they play, a unit's in the place of its shots. `drawn` says which units
    gave way to their shots after all, and which photos kept their length."""
    laid_out: list[dict[str, Any]] = []
    undrawn, kept = (drawn.undrawn, drawn.kept) if drawn is not None else ((), ())
    for screen in film.sequence:
        if screen.unit.kind == JOIN:
            continue
        if screen.unit.key in undrawn:
            laid_out += [rows[key] for key in screen.shots]
            continue
        settled = {} if screen.near in kept else film.lengths
        row = _row_of(screen, rows, settled)
        if _cuts_into(laid_out, screen):
            laid_out[-1]["join_after"] = CUT
        if _cuts_out(screen):
            row["join_after"] = CUT
        laid_out.append(row)
    return laid_out


def _row_of(
    screen: OnScreen, rows: Mapping[str, dict[str, Any]], lengths: Mapping[str, float]
) -> dict[str, Any]:
    near, seconds = rows[screen.near], screen.seconds
    if screen.shots:
        seconds = lengths.get(screen.near, seconds)
    row = near | {"end": near["start"] + seconds}
    if screen.unit.kind in {GROUP, RUN} and not screen.unit.repeated:
        row |= {"members": [rows[key] for key in screen.shots]} | _STANDS_IN_THE_PLAN
    if not screen.shots:
        mode = "motion" if screen.unit.effect == CHAIN else "still"
        row |= {"asset_id": screen.unit.key, "near": screen.near, "render_mode": mode}
    return row


def _cuts_into(film: Sequence[object], row: OnScreen) -> bool:
    """Whether the shot before this unit cuts to it: a passage begins where that one ends."""
    return row.unit.kind == PASSAGE and bool(film)


def _cuts_out(row: OnScreen) -> bool:
    """Whether the unit cuts to the shot after it. How the film goes into its ending is the
    ending's own affair."""
    return row.unit.kind == PASSAGE and row.unit.beside[1] is not None


# Pictures that share a screen or follow each other on it stand still and make no sound, also the
# photo of a Live Photo that plays on its own.
_STANDS_IN_THE_PLAN: dict[str, Any] = {
    "render_mode": "still",
    "live": None,
    "has_music": False,
    "sound_off": False,
    "speech": [],
}


def _standing(clip: AssemblyClip) -> AssemblyClip:
    return replace(
        clip,
        is_photo=True,
        has_music=False,
        sound_off=False,
        speech=(),
        sound_margins=None,
        sound_tail=0.0,
        tail_reach=0.0,
        head_reach=0.0,
    )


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

    def get_ready(self, clips: Sequence[AssemblyClip]) -> None:
        """Before these are drawn for the film, get what they need from elsewhere, for all at once."""
        self.get_ready_for(
            _asked(self.units[clip.asset_id].unit, clip.duration, clip.moments)
            for clip in clips
            if clip.moments is not None and self.can(clip)
        )

    def get_ready_for(self, asked: Iterable[UnitToDraw]) -> None:
        try:
            self.studio = with_ground_for_all(tuple(asked), self.studio)
        except Exception:  # WHY: each unit still asks for its own when it is drawn
            logger.debug("The drawn units could not be got ready", exc_info=True)

    def __call__(self, clip: AssemblyClip) -> AssemblyClip | None:
        assert clip.moments is not None  # noqa: S101
        try:
            return self.draw(self.units[clip.asset_id], clip.duration, clip.moments)
        except Exception:  # WHY: the one drawn for the plan is still there to play
            logger.debug("A unit could not be drawn at its beat length", exc_info=True)
            return None

    def draw(
        self, source: _Source, seconds: float, moments: UnitMoments, *, sketch: bool = False
    ) -> AssemblyClip:
        """The unit's one clip, under its own key. Raises when it can't be drawn or played."""
        unit, clips = source.unit, source.clips
        asked = _asked(unit, seconds, moments, sketch=sketch)
        drawn = self.drawers[unit.effect or ""](asked, clips, self.studio)
        if not 0 < drawn.duration <= seconds + ROUNDING:
            raise CannotDraw("A drawn unit is empty or longer than planned")
        check_plays(drawn.path, drawn.duration)
        self.units[unit.key] = source
        self.files.add(drawn.path)
        shots = tuple(shot for clip in clips for shot in (clip.cells or (clip,)))
        near = source.near
        if unit.repeated:
            # The closing shot keeps its sound and ends exactly where the cut did.
            drawn = replace(drawn, head_reach=0.0, tail_reach=0.0, sound_margins=None)
        elif unit.kind in {GROUP, RUN}:
            drawn, shots = _standing(drawn), tuple(_standing(shot) for shot in shots)
        elif unit.effect != CHAIN:
            # A video in slow motion needs less of its source for the same time on screen.
            tail = near.tail_reach / (unit.speed or 1.0)
            drawn = replace(drawn, tail_reach=tail, is_photo=near.is_photo)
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
            cells=shots if len(shots) > 1 else (),
            slot_timing=None,
            instead=clips,
            extra=not clips,
            outgoing_transition=clips[-1].outgoing_transition if clips else None,
        )


def _asked(unit: Unit, seconds: float, moments: UnitMoments, *, sketch: bool = False) -> UnitToDraw:
    at = iter(moments.at)
    enters = tuple(None if row.enters is None else next(at) for row in unit.pictures)
    return UnitToDraw(unit, seconds, enters, next(at, None), sketch)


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
    plan = None
    try:
        plan = usable_plan(params)
        if plan is None:
            return clips, 0.0
        drawings = directory / DRAWINGS_DIR
        if plan.units:
            drawings.mkdir(parents=True, exist_ok=True)
        if draws_slowly(params.config, _canvas(params), {unit.effect for unit in plan.units}):
            logger.warning("Drawing heavy effects on the processor can add time to this film")
        extras = [key for unit in plan.units for key in unit.added]
        pictures = picture_files(params, extras, directory)
        gone = {key for key in extras if key not in pictures}
        shots = _shots(clips)
        names = {shot.asset_id: shot.location_name for shot in shots if shot.location_name}
        motion = {shot.asset_id: shot for shot in shots if not shot.is_photo}
        studio = Studio(params, settings, drawings, pictures, names, motion=motion)
        lengths = UnitLengths(studio, _DRAWERS)
        film, extra, refused, drawn = _drawn(params, plan, clips, lengths, stills, gone)
        lengths.studio.ground.clear()
    except Exception as error:  # WHY: an effect that can't be read costs only itself
        logger.warning(
            "The cut's effects could not be used; it renders without them: %s", _why(error)
        )
        logger.debug("Dynamic plan unusable", exc_info=True)
        if plan is not None:
            nothing = replace(plan, units=(), passages=(), lengths={})
            why = f"the cut's effects could not be used: {_why(error)}"
            settings.drawn_effects = DrawnEffects(nothing, _shots(clips), left_out=(why,))
        return clips, 0.0
    left_out = [
        coded_warning(EFFECT_LEFT_OUT, effect=unit.effect, detail=why) for unit, why in refused
    ]
    if gone:
        left_out.append(f"{len(gone)} of the effects' extra pictures can't be shown")
    settings.drawn_effects = replace(
        drawn, gone=(*gone, *drawn.gone), left_out=(*left_out, *drawn.left_out)
    )
    for said in left_out[: len(refused)]:
        logger.warning("%s", render_warning(said))
    lengths.in_film = frozenset(clip.asset_id for clip in film if clip.moments is not None)
    settings.unit_lengths = lengths
    _certify(settings, clips, film)
    return film, extra


def _shots(clips: Iterable[AssemblyClip]) -> tuple[AssemblyClip, ...]:
    return tuple(shot for clip in clips for shot in (clip.cells or (clip,)))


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


# A unit as it was drawn: which one, what it shows, and how long.
_Drawing = tuple[str, tuple[str, ...], float]


def _drawing(row: OnScreen) -> _Drawing:
    return row.unit.key, tuple(picture.asset_id for picture in row.unit.pictures), row.seconds


def _drawn(
    params: GenerationParams,
    plan: DynamicPlan,
    clips: list[AssemblyClip],
    lengths: UnitLengths,
    stills: StillLengths,
    gone: set[str],
) -> tuple[list[AssemblyClip], float, list[Refused], DrawnEffects]:
    """The film's clips, the seconds they run past the cut, what is left out of it, and what the
    app is told of it. `gone` are the extra pictures that couldn't be fetched."""
    cut_clips, asked = clips, len(plan.passages)
    titles = lengths.studio.settings.title_screens
    # What was lost on the way, and why each.
    refused, missing = list[Refused](), dict[str, str]()
    done: dict[_Drawing, AssemblyClip] = {}
    lasts = None
    while True:
        clips, plan = _with_passages(cut_clips, plan)
        fit = partial(_fitted, params, shots=_with_their_slots(clips), titles=titles, lasts=lasts)
        film = fit(plan, departed=missing)
        if (other := _grouped_again(params, plan, film, missing, fit)) is not None:
            plan = other
            continue
        if (fewer := _without_empty_passages(plan, film)) is not None:
            refused += _for_what_they_lost(film.refused, missing)
            plan = fewer
            continue
        if lasts is None:
            # With every picture there: the film its song was made for (`planned_units`).
            lasts = film.extra
            if gone:
                missing |= dict.fromkeys(gone, _why(SourceMissing()))
                continue
        failed, lost = _draw_units(film, clips, lengths, done)
        refused += _for_what_they_lost(film.refused, missing)
        refused += failed
        if not failed and not lost:
            break
        missing |= {key: _why(error) for _, error in lost for key in error.asset_ids}
        # The others stay as they were drawn; the photos around them settle again.
        undrawn = [unit for unit, _ in failed]
        stand = tuple(row.unit for row in film.effects if row.unit not in undrawn)
        plan = replace(plan, units=stand, lengths={})
    result, unchanged = _in_place(film, clips, done, stills)
    if film.extra + unchanged > film.most_extra + ROUNDING:
        raise CannotDraw("The photos beside the effects could not be made shorter")
    said = _say_left_out(asked - len(plan.passages), asked)
    kept = _kept_lengths(film, result)
    drawn = DrawnEffects(plan, _shots(cut_clips), tuple(missing), kept, left_out=said, lasts=lasts)
    return result, film.extra + unchanged, refused, drawn


def _for_what_they_lost(refused: Iterable[Refused], missing: Mapping[str, str]) -> list[Refused]:
    """Why each unit is left out: one too small for a layout after a loss is, for what it lost."""
    return [
        (unit, next((missing[key] for key in unit.extra if key in missing), why))
        for unit, why in refused
    ]


def _grouped_again(
    params: GenerationParams,
    plan: DynamicPlan,
    film: FittedFilm,
    missing: Mapping[str, str],
    fit: Callable[..., FittedFilm],
) -> DynamicPlan | None:
    """The plan with another group of the pictures that are left, for the first one that lost too
    many for its own layout; None when there is none to make. The planner chooses it, as it chose
    the group. A render worker makes none: it plays what it was sent, or less."""
    unit = next(
        (unit for unit, _ in film.refused if not missing.keys().isdisjoint(unit.extra)), None
    )
    if unit is None or params.film_effects is not None:
        return None
    frame, in_4k = frame_of(_canvas(params)), is_4k(_canvas(params))
    for other in group_again(unit, missing, vetted_pictures(params), frame, plan.seed):
        if other.effect not in _DRAWERS or not allowed(
            params.config.effects, other.effect, in_4k=in_4k
        ):
            continue
        units = tuple(other if one == unit else one for one in plan.units)
        made = replace(plan, units=units, lengths={})
        if any(row.unit.key == other.key for row in fit(made, departed=missing).effects):
            logger.info("The film's %s group is made anew as a %s", unit.effect, other.effect)
            return made
    return None


def _say_left_out(left_out: int, asked: int) -> tuple[str, ...]:
    if not left_out:
        return ()
    logger.warning(
        "%d of the film's %d themed moments are left out: their shots play by date", left_out, asked
    )
    return (f"{left_out} of the film's {asked} themed moments are left out",)


def _kept_lengths(film: FittedFilm, clips: Sequence[AssemblyClip]) -> tuple[str, ...]:
    """The photos that should have changed their length beside a unit, and didn't."""
    held = {clip.asset_id: clip.duration for clip in clips if clip.moments is None}
    return tuple(
        key
        for key, seconds in film.lengths.items()
        if key in held and abs(held[key] - seconds) > ROUNDING
    )


def _with_their_slots(
    clips: Iterable[AssemblyClip],
) -> list[tuple[AssemblyClip, tuple[str, ...]]]:
    """Every shot of the film with the ids that share its screen, none for one on its own."""
    return [
        (shot, tuple(cell.asset_id for cell in clip.cells))
        for clip in clips
        for shot in (clip.cells or (clip,))
    ]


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
    todo = [row for row in film.effects if row.unit.kind != JOIN and _drawing(row) not in done]
    sketch = bool(lengths.studio.settings.beat_times)
    lengths.get_ready_for(_asked(row.unit, row.seconds, _moments(row)) for row in todo)
    for drawn, row in enumerate(todo):
        _say_it_goes_on(lengths.studio.params, drawn, len(todo))
        members = tuple(clip for clip, _ in groupby(clip_of[key] for key in row.shots))
        source = _Source(row.unit, members, clip_of[row.near])
        try:
            done[_drawing(row)] = lengths.draw(source, row.seconds, _moments(row), sketch=sketch)
        except SourceMissing as error:
            if error.asset_ids & set(row.unit.extra):
                lost.append((row.unit, error))
            else:
                failed.append((row.unit, _why(error)))
        except Exception as error:  # WHY: its own shots play instead; the other units stand
            logger.debug("A unit of the dynamic plan could not be drawn", exc_info=True)
            failed.append((row.unit, _why(error)))
    return failed, lost


def _say_it_goes_on(params: GenerationParams, done: int, total: int) -> None:
    """Tell the app that waits for a worker's film that it isn't stuck: drawing takes minutes."""
    if params.film_effects is not None and params.progress_callback is not None:
        said = coded(Stage.RENDER_SOURCES_PREPARED, done=done, total=total)
        params.progress_callback("extract", done / total, said)


def _ids(clip: AssemblyClip) -> set[str]:
    return {cell.asset_id for cell in clip.cells} or {clip.asset_id}


def _join(unit: Unit) -> DrawnJoin:
    _, into = unit.chosen
    return DrawnJoin(unit.effect or "", into, unit.options)


def _put(film: list[AssemblyClip], row: OnScreen, drawn: AssemblyClip) -> None:
    """Add a unit's drawing to the film so far, with the plain cuts it asks for around it."""
    if _cuts_into(film, row):
        film[-1] = replace(film[-1], outgoing_transition=CUT)
    film.append(replace(drawn, outgoing_transition=CUT) if _cuts_out(row) else drawn)


def _ending_earlier(clip: AssemblyClip, seconds: float) -> AssemblyClip:
    """A Live Photo that plays, up to this second: what it doesn't show any more is past its end.
    Nobody speaks in it, so its sound isn't moved under its neighbours either."""
    past = clip.tail_reach + clip.duration - seconds
    return replace(clip, duration=seconds, tail_reach=past, sound_margins=None)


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
            _put(result, row, done[_drawing(row)])
            continue
        clip = clip_of[row.near]
        if before is not None and set(before.shots) & _ids(clip):
            continue  # the other half of a shared screen
        if (seconds := film.lengths.get(clip.asset_id)) is not None:
            if not clip.is_photo:
                clip = _ending_earlier(clip, seconds)
            elif stills.can(clip):
                clip = drawn_at_length(stills, clip, replace(clip, duration=seconds))
            unchanged += clip.duration - seconds
        result.append(clip)
    return result, unchanged
