"""Shared production composition for the store-backed editorial planner."""

from __future__ import annotations

import functools
import json
import logging
from collections.abc import Callable, Mapping, Sequence
from contextlib import ExitStack
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, TypeVar, cast

from immich_memories.analysis.clips.motion_outcomes import MotionOutcomeReplay
from immich_memories.analysis.clips.same_recording import SameRecording
from immich_memories.analysis.corpus.admission import (
    EditorialDependencies,
    EditorialSelectionRequest,
    SourceScope,
)
from immich_memories.analysis.corpus.admission_drops import admission_drops
from immich_memories.analysis.corpus.trace import Trace
from immich_memories.analysis.dynamic.saved import keep_dynamic_plan
from immich_memories.analysis.film.photo_pace import PHOTO_SECONDS
from immich_memories.analysis.judgments.text_artifacts import TextPromptArtifacts
from immich_memories.analysis.judgments.text_gateway import (
    SyncTextPromptRequester,
    semantic_text_model_identity,
)
from immich_memories.analysis.places.names import place_names_for
from immich_memories.analysis.preparation.document_ocr import document_ocr_port
from immich_memories.analysis.reading.demand import demand_reader_factory
from immich_memories.analysis.reading.episode_answers import TEXT_EPISODE_SCHEMA_VERSION
from immich_memories.analysis.reading.episode_prompt import (
    EARLIER_EPISODE_PROMPT_VERSION,
    TEXT_EPISODE_PROMPT_VERSION,
)
from immich_memories.analysis.reading.episode_reader import CachedTextEpisodeReader
from immich_memories.analysis.reading.evidence_provenance import AttemptEvidenceProvenance
from immich_memories.analysis.reading.people_identities import adapt_editorial_people
from immich_memories.analysis.runtime.backend import ProductionPostCardBackend
from immich_memories.analysis.runtime.cut_effects import (
    projected_cut,
    settled_with_looks,
)
from immich_memories.analysis.runtime.evidence import (
    AnnotationReadings,
    EvidencePreparation,
)
from immich_memories.analysis.runtime.film_bodies import FilmBodies
from immich_memories.analysis.runtime.film_faces import FilmFaces
from immich_memories.analysis.runtime.film_preparation import FilmPreparation
from immich_memories.analysis.runtime.film_reach import film_reach
from immich_memories.analysis.runtime.group_counts import count_extra_pictures
from immich_memories.analysis.runtime.orchestration import TextEditorialPlanner
from immich_memories.analysis.runtime.places_to_name import pictures_to_name
from immich_memories.analysis.runtime.plan import EditorialPlan
from immich_memories.analysis.runtime.ports import EditorialRuntimePorts, KnownEditedCache
from immich_memories.analysis.runtime.settled_duration import automatic_cut_timing, fit_to_cut
from immich_memories.analysis.runtime.source_route import (
    CutSettled,
    EditorialSourcePlan,
    metadata_demand,
)
from immich_memories.analysis.sources.album_index import (
    ALBUM_MEMBERS_NAME,
    RunAlbumNames,
    record_album_index,
)
from immich_memories.analysis.sources.event_scope import (
    SpecialEventAdmission,
    validate_special_event_scope,
)
from immich_memories.analysis.sources.household import source_accounts
from immich_memories.analysis.sources.pool import EditorialSourcePool
from immich_memories.analysis.sources.snapshot import AttemptSourceSnapshots
from immich_memories.analysis.sources.thumbnail_prefetch import cached_preview_bytes
from immich_memories.analysis.sources.window_context import (
    FullEditorialSource,
    library_source_scope,
)
from immich_memories.analysis.stories.event_story import PrintedNear
from immich_memories.analysis.stories.rule_episodes import (
    EpisodeReader,
    RuleEpisodeReader,
)
from immich_memories.analysis.structure.extra_pictures import GROUP_MATERIAL
from immich_memories.api.access_clients import AccessBoundClient
from immich_memories.api.models import Asset, VideoClipInfo
from immich_memories.api.person_expression import PersonExpression
from immich_memories.config.models.resources import PRIMARY_ACCOUNT
from immich_memories.db import open_store
from immich_memories.free_text.printed import ImmichPrintedText
from immich_memories.operations.cut_progress import ANALYSIS_PHASE, StageUpdate, announcing_stages
from immich_memories.photos.body_model import body_model_path
from immich_memories.planning.auto_duration import DURATION_FROM_DURATION_FLAG
from immich_memories.processing.editorial_timing import EditorialTimingPolicy
from immich_memories.processing.shot_faces import ShotFaces
from immich_memories.processing.shot_layout import FilmScreen
from immich_memories.progress_text import Stage
from immich_memories.security import write_secret_file
from immich_memories.store.episode_readings import EpisodeReadingProducer
from immich_memories.timeperiod import DateRange
from immich_memories.tracking.timed import timed

if TYPE_CHECKING:
    from immich_memories.analysis.runtime.smart_pipeline import (
        ClipWithSegment,
        PipelineConfig,
        SmartPipeline,
    )
    from immich_memories.api.sync_client import SyncImmichClient
    from immich_memories.cache.thumbnail_cache import ThumbnailCache
    from immich_memories.config.loader import Config

logger = logging.getLogger(__name__)

_Row = TypeVar("_Row")


@dataclass(frozen=True, slots=True)
class EditorialRunContext:
    """Exact source and product facts shared by the CLI and UI entry points."""

    key: str
    label: str
    product: str
    date_ranges: tuple[DateRange, ...]
    target_seconds: float
    artifact_dir: Path
    people: tuple[str, ...] = ()
    person_match: Literal["and", "or"] = "and"
    accept_any_provenance: bool = False
    trip: bool = False
    album_ref: str | None = None
    special_event_id: str | None = None
    event_asset_ids: tuple[str, ...] = ()
    event_admission: SpecialEventAdmission | None = None
    owner_excluded_asset_ids: tuple[str, ...] = ()
    owner_required_asset_ids: tuple[str, ...] = ()
    target_source: str = "runtime"
    # What set target_seconds: --duration, --short-form, the material or the
    # preset floor. Carried so a run record can say why a film is this long.
    duration_source: str = DURATION_FROM_DURATION_FLAG
    base_brief: str | None = None
    # The album is a pool curated for `base_brief`, its written subject: its pictures stand on
    # that subject (`EditorialIntent.pool_is_subject`). Set by `generate --from-album --subject`.
    pool_is_subject: bool = False
    # What the free-text request asked left out, for a subject pool only (#2061).
    pool_excluded_phrases: tuple[str, ...] = ()
    # A named person that request excluded, by people-file id, for a subject pool only.
    pool_excluded_person_ids: tuple[str, ...] = ()
    motion_outcome_replay: MotionOutcomeReplay | None = None
    person_expression: PersonExpression | None = None
    render_timing: EditorialTimingPolicy | None = None
    # The film's canvas and look, for selection to count shared slots once (#2468).
    film_screen: FilmScreen | None = None
    hemisphere: Literal["north", "south"] = "north"
    # The birthday a birthday film celebrates ("MM-DD"), from `--birthday`: its subject's
    # birthday is a story of its own on every photographed occurrence of it.
    celebrated_birthday: str | None = None
    # What the film is the occasion of, in the film's language (`Case.occasion`).
    occasion: str = ""
    # The forwarded copies that fill gaps in the film's camera timeline (`corpus.forwarded_fallback`),
    # by asset id, chosen by the CLI; empty while `analysis.forwarded_copies_when_short` is off.
    forwarded_stand_ins: tuple[str, ...] = ()
    window_origin: str | None = None  # why a window nobody typed starts where it does
    # The film's sharing level: just_us, family or shareable (`audience.shareability.LEVELS`).
    audience: str = "family"
    # The Immich accounts the run reads (`primary` plus names under `immich.accounts`).
    # Empty reads the primary client alone, exactly as a run always has.
    accounts: tuple[str, ...] = ()
    # The fetch's own resolved condition (face ids, after the people store and roster) and
    # the household account each face counts on. `person_expression` above is display
    # names for the brief; a carrier is checked against THIS at build_result (#1954).
    resolved_person_condition: PersonExpression | None = None
    face_accounts: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Canonicalize exact windows while preserving every intentional gap."""
        self._check_render_policy()
        self._adopt_person_expression()
        self._check_identity()
        self._adopt_special_event_members()
        ordered = tuple(sorted(self.date_ranges, key=lambda window: (window.start, window.end)))
        if any(window.start > window.end for window in ordered):
            raise ValueError("editorial date windows must start before they end")
        # Birthday history can overlap its rolling year. Keep both semantic
        # windows; acquisition coalesces repeated asset IDs before selection.
        object.__setattr__(self, "date_ranges", ordered)
        if not ordered:
            raise ValueError("editorial runs need exact semantic date windows")

    def _check_render_policy(self) -> None:
        if self.hemisphere not in ("north", "south"):
            raise ValueError("editorial hemisphere must be north or south")
        if self.render_timing is not None and (
            not isinstance(self.render_timing, EditorialTimingPolicy)
            or self.render_timing.target_seconds != self.target_seconds
            or self.render_timing.memory_type != self.product
        ):
            raise ValueError("Runtime rendering policy disagrees with the requested memory")

    def _adopt_person_expression(self) -> None:
        if self.resolved_person_condition is not None and not isinstance(
            self.resolved_person_condition, PersonExpression
        ):
            raise ValueError("runtime resolved people condition must be a validated expression")
        if self.person_expression is None:
            return
        if not isinstance(self.person_expression, PersonExpression):
            raise ValueError("runtime people condition must be a validated expression")
        if self.people and set(self.people) != set(self.person_expression.leaf_values):
            raise ValueError("runtime people names and grouped condition disagree")
        object.__setattr__(self, "people", self.person_expression.leaf_values)

    def _check_identity(self) -> None:
        if any(not value.strip() for value in (self.key, self.label, self.product)):
            raise ValueError("editorial run identity cannot be blank")
        if self.target_seconds <= 0:
            raise ValueError("editorial target duration must be positive")
        if self.pool_is_subject and (
            self.product != "album" or not (self.base_brief or "").strip()
        ):
            raise ValueError("a subject pool is an album handed over with its written subject")

    @property
    def pool_subject(self) -> str | None:
        """The written subject this run's album was curated for, or None for any other run."""
        return self.base_brief if self.pool_is_subject else None

    @property
    def excluded(self) -> tuple[str, ...]:
        """What this run's subject pool asked left out, or nothing for any other run."""
        return self.pool_excluded_phrases if self.pool_is_subject else ()

    @property
    def excluded_person_ids(self) -> tuple[str, ...]:
        """A named person this run's subject pool excluded, or nothing for any other run."""
        return self.pool_excluded_person_ids if self.pool_is_subject else ()

    def _adopt_special_event_members(self) -> None:
        members = validate_special_event_scope(
            self.special_event_id, self.event_asset_ids, product=self.product
        )
        object.__setattr__(self, "event_asset_ids", members)
        if self.event_admission is None:
            return
        if not isinstance(self.event_admission, SpecialEventAdmission):
            raise ValueError("special event admission must be an explicit validated record")
        self.event_admission.validate_scope(self.special_event_id, members, product=self.product)

    @property
    def case_ranges(self) -> tuple[DateRange, ...]:
        """The dates the film describes, independent of how its pool was discovered."""
        return self.date_ranges


def _asset(source: Asset | VideoClipInfo) -> Asset:
    return source.asset if isinstance(source, VideoClipInfo) else source


def _projected_rendering(
    result: Any,
    candidates: Any,
    plan: EditorialPlan,
    *,
    config: Config,
    backend: ProductionPostCardBackend,
    include_live_photos: bool,
    on_settled: CutSettled | None = None,
) -> EditorialSourcePlan:
    """Re-time the chosen carriers and record the exact intervals the renderer will use."""
    projected = projected_cut(
        result, candidates, config=config, backend=backend, include_live_photos=include_live_photos
    )
    if projected.plan.selected_asset_ids != plan.selected_asset_ids:
        raise ValueError("editorial source projection changed final membership")
    context = backend._context
    projection = {
        "format": "editorial-source-rendering-v1",
        "selected_ids": list(projected.plan.selected_asset_ids),
        "adjustments": list(projected.render_adjustments),
        "allow_live_motion": include_live_photos,
        "intervals": {
            row.asset_id: [row.start_time, row.end_time] for row in projected.plan.selections
        },
    }
    write_secret_file(
        context.artifact_dir / "render-projection.private.json", json.dumps(projection, indent=2)
    )
    if on_settled is not None:
        _tell_settled(on_settled, projected.plan, backend._context.artifact_dir)
    if projected.render_timing:
        timing, released = automatic_cut_timing(
            result.plan, projection, context.render_timing, context.duration_source
        )
        # The makers see the original budget. The render still has that room after fitting.
        with ExitStack() as resources:
            dynamic = keep_dynamic_plan(
                lambda: backend.dynamic_step(result),
                lambda: settled_with_looks(
                    result,
                    projected,
                    config,
                    backend,
                    backend.walks(projected, resources),
                    backend.actions(projected, resources),
                    backend.photo_of,
                ),
                backend._context.artifact_dir,
                result.plan.get(PHOTO_SECONDS),
                released_seconds=released,
            )
        count_extra_pictures(result.plan.get(GROUP_MATERIAL), dynamic)
        return fit_to_cut(projected, result.plan, context, dynamic, timing, projection)
    return projected


def _tell_settled(on_settled: CutSettled, plan: EditorialPlan, folder: Path) -> None:
    try:
        on_settled(frozenset(plan.selected_asset_ids), folder)
    except Exception as error:  # WHY: what is added to a cut never costs the cut itself
        logger.warning("An addition to the cut failed: %s", type(error).__name__)


class RuntimeEditorialPlanner:
    """Replayable planner over the library's prepared evidence."""

    def __init__(
        self,
        planner: TextEditorialPlanner,
        *,
        asset_ids: tuple[str, ...] | None = None,
        config: Config | None = None,
        backend: ProductionPostCardBackend | None = None,
    ) -> None:
        self._planner = planner
        self._config = config
        self._backend = backend
        self._asset_ids = frozenset(asset_ids) if asset_ids is not None else None
        self.last_attempt_directory: Path | None = None
        self._prepare_annotations: Callable[..., Any] | None = None

    def plan(
        self,
        candidates: tuple[ClipWithSegment, ...],
        *,
        trace: Trace,
    ) -> EditorialPlan:
        return self._planner.plan(
            self._narrowed(candidates, lambda row: row.clip.asset), trace=trace
        )

    def _narrowed(
        self, rows: Sequence[_Row], asset_of: Callable[[_Row], Asset]
    ) -> tuple[_Row, ...]:
        """Apply the run's explicit membership to any source shape."""
        if self._asset_ids is None:
            return tuple(rows)
        return tuple(row for row in rows if asset_of(row).id in self._asset_ids)

    def _owed_work(self, sources: Sequence[Asset | VideoClipInfo]) -> dict[str, Any]:
        """What the store says this cut still owes, so its opening estimate charges only that.

        Counted as the cut's own first pass counts it: clips are left to the refinement.
        """
        config = self._config
        if config is None:
            return {}
        from sqlalchemy.exc import SQLAlchemyError

        from immich_memories.analysis.preparation.scope import owed_by_producer

        work: dict[str, Any] = {
            "model_reader": config.editorial.resolve_reader(config.llm.model) != "rules"
        }
        try:
            owed = owed_by_producer(config, open_store(config), sources, inspect_clips=False)
        except SQLAlchemyError:
            # The cut reports an unreadable store itself; an estimate never fails it first.
            return work
        return work | {"owed": len(set().union(*owed.values()))}

    @timed("selection")
    def plan_source(
        self,
        sources: Sequence[Asset | VideoClipInfo],
        *,
        trace: Trace,
        include_live_photos: bool = True,
        hdr_only: bool = False,
        on_stage: Callable[[StageUpdate], None] | None = None,
        on_settled: CutSettled | None = None,
    ) -> EditorialSourcePlan:
        """Keep a durable attempt and isolate artifacts before doing any source work."""
        from immich_memories.operations.editorial_attempt import EditorialAttempt

        if self._backend is None:
            raise RuntimeError("editorial source route is not configured")
        context = self._backend._context
        request = {
            "key": context.key,
            "product": context.product,
            "target_seconds": context.target_seconds,
            "duration_source": context.duration_source,
            "audience": context.audience,
            "hemisphere": context.hemisphere,
            "date_ranges": [[r.start.isoformat(), r.end.isoformat()] for r in context.case_ranges],
            "requested_assets": [_asset(source).id for source in sources],
            "include_live_photos": include_live_photos,
            "hdr_only": hdr_only,
        } | ({"window_origin": context.window_origin} if context.window_origin else {})
        if self._config is not None:
            from immich_memories.operations.editorial_runs_budget import (
                keep_editorial_runs_in_budget,
            )

            # Before this attempt exists, so the budget never weighs the run that is starting.
            keep_editorial_runs_in_budget(self._config)
        with EditorialAttempt(
            context.artifact_dir, request=request, **self._owed_work(sources)
        ) as attempt:
            self.last_attempt_directory = attempt.directory
            self._backend._context = replace(context, artifact_dir=attempt.directory)

            def stage(update: StageUpdate) -> None:
                update = attempt.stage(update)
                if on_stage is not None:
                    on_stage(update)

            try:
                result = self._plan_source(
                    sources,
                    trace=trace,
                    include_live_photos=include_live_photos,
                    hdr_only=hdr_only,
                    on_stage=stage,
                    on_settled=on_settled,
                )
                structure = self._backend.last_structure_result
                drops = admission_drops(trace)
                attempt.complete(
                    selected=len(result.plan.selections),
                    outcome="selected" if result.plan.selections else "no_selection",
                    duration_realization=result.duration_realization,
                    calls_by_stage=structure.plan.get("calls_by_stage") if structure else None,
                    reason=result.no_selection_reason,
                    admission_drops=drops.as_record() if drops is not None else None,
                )
                return replace(result, structure_plan=structure.plan) if structure else result
            finally:
                self._backend._context = context

    def _plan_source(
        self,
        sources: Sequence[Asset | VideoClipInfo],
        *,
        trace: Trace,
        include_live_photos: bool = True,
        hdr_only: bool = False,
        on_stage: Callable[[StageUpdate], None] | None = None,
        on_settled: CutSettled | None = None,
    ) -> EditorialSourcePlan:
        """Read canonical evidence directly; never fall back to subjective pool analysis."""
        if self._config is None or self._backend is None:
            raise RuntimeError("editorial source route is not configured")
        config, backend = self._config, self._backend
        previous_live_motion = backend.allow_live_motion
        backend.allow_live_motion = include_live_photos
        try:
            sources = self._narrowed(sources, _asset)
            if on_stage is not None:
                on_stage(StageUpdate(Stage.CUT_METADATA, ANALYSIS_PHASE))
            # The readers and the structure planner announce through the
            # context, since the callback never reaches that deep.
            with announcing_stages(on_stage):
                prepared, reach = self._prepared_source(
                    trace=trace, on_stage=on_stage, demanded=[_asset(s).id for s in sources]
                )
                candidates = metadata_demand(
                    prepared,
                    sources,
                    photo_seconds=config.photos.duration,
                    hdr_only=hdr_only,
                )
                backend.last_structure_result = None
                plan = self._planner.plan_prepared(
                    candidates,
                    prepared=prepared,
                    trace=trace,
                    on_stage=on_stage,
                )
            if plan.unavailable_reason is not None:
                raise RuntimeError(
                    f"editorial source evidence unavailable: {plan.unavailable_reason}"
                )
            if reach is not None and (unread := set(plan.selected_asset_ids) - reach):
                raise RuntimeError(f"the cut selected {len(unread)} picture(s) it never prepared")
            result = backend.last_structure_result
            if not plan.selections:
                return EditorialSourcePlan(
                    candidates,
                    plan,
                    duration_realization=result.plan.get("duration_realization")
                    if result
                    else None,
                    no_selection_reason=_no_selection_reason(result),
                )
            if result is None:
                raise RuntimeError("editorial source route has no completed structure result")
            if on_stage is not None:
                on_stage(StageUpdate(Stage.CUT_TIMING))
            return _projected_rendering(
                result,
                candidates,
                plan,
                config=config,
                backend=backend,
                include_live_photos=include_live_photos,
                on_settled=on_settled,
            )
        finally:
            backend.allow_live_motion = previous_live_motion

    def _prepared_source(
        self,
        *,
        trace: Trace,
        on_stage: Callable[[StageUpdate], None] | None,
        demanded: Sequence[str],
    ) -> tuple[Any, frozenset[str] | None]:
        if self._prepare_annotations is None:
            return self._planner.prepare_source(trace=trace), None
        # Preparation covers what the film can reach; the rest of the window is read
        # as metadata for the grouping (#1181). The preliminary pass only admits, so
        # it cuts no groups, and only the final pass belongs to the plan trace.
        preliminary = self._planner.prepare_source(
            trace=Trace(), video_reach=frozenset(), group=False
        )
        reach = film_reach(preliminary.candidates, preliminary.kept_ids(demanded))
        logger.info(
            "preparing %d of %d pictures in the window", len(reach), len(preliminary.candidates)
        )
        exclusions = self._prepare_annotations(preliminary, on_stage, reach)
        final = self._planner.prepare_source(
            trace=trace, evidence_exclusions=exclusions, video_reach=reach
        )
        return final, reach


def _no_selection_reason(result) -> str | None:
    """Why the contract declined the cut, when it did; None for any other empty cut.

    A declined cut can still hold the carriers the editor picked (an on-this-day film whose
    pictures come from one year, #2467), so the reason comes from the verdict, not from an
    empty carrier list. A people condition that excluded the whole pool writes its own reason
    there (`with_people_condition_exclusion`, #1954).
    """
    if result is None or result.plan.get("status") != "insufficient_material":
        return None
    return result.plan.get("intent_report", {}).get("reason")


def _recorded(requester, stage: str, directory: Callable[[], Path]):
    """Keep the private prompt transcript of a reading stage, so `runs why` can show it."""
    if not isinstance(requester, SyncTextPromptRequester):
        return requester
    return replace(requester, artifacts=TextPromptArtifacts(directory, stage=stage))


def _reading_requesters(config, ports, reader_mode):
    if reader_mode == "rules":
        return "rules-v1", None
    return (
        semantic_text_model_identity(config.llm, thinking=False),
        ports.episode_requester_factory(config),
    )


def _primary_owner_id(client: FullEditorialSource, accounts: tuple[str, ...]) -> str | None:
    """Open a household run's accounts before editing; the primary's user wins copy ties.

    A one-account run folds nothing across owners, so it keeps no owner (None).
    """
    if not accounts:
        return None
    if not isinstance(client, AccessBoundClient):
        raise TypeError("a run that names accounts reads through an AccessBoundClient")
    opened = client.open_accounts(accounts)
    return opened[PRIMARY_ACCOUNT].user.id if PRIMARY_ACCOUNT in opened else None


def _printed_near(client: object) -> PrintedNear | None:
    """Immich's OCR over screens and documents, when this client can search Immich's metadata."""
    if not callable(getattr(client, "search_metadata", None)):
        return None
    return ImmichPrintedText(cast(Any, client)).screen_reads


def build_editorial_planner(
    *,
    client: FullEditorialSource,
    config: Config,
    thumbnail_cache: ThumbnailCache,
    context: EditorialRunContext,
    source_pool: EditorialSourcePool,
    dry_run: bool = False,
    ports: EditorialRuntimePorts | None = None,
) -> RuntimeEditorialPlanner:
    """Build the only production selector from the library's prepared evidence."""
    if dry_run:
        raise ValueError("Dry-run prepares a request without constructing a selector")
    reader_mode = config.editorial.resolve_reader(config.llm.model)
    # A plain date range is cut from the same dates, places, favourites and people as a month.
    # Only a written subject asks what the pictures are about, which no metadata can answer.
    if reader_mode == "rules" and context.base_brief:
        raise ValueError(
            "a written subject needs a model reader: the rules reader cuts from dates, places, "
            "favourites and people only. Drop the subject to cut the date range as it is, "
            "or configure a model reader (llm.model) to cut it about the subject."
        )
    accounts = source_accounts(client, context.accounts)
    store = open_store(config)
    runtime_ports = ports or EditorialRuntimePorts()
    context_by_id = runtime_ports.load_people()
    people = adapt_editorial_people(context_by_id)
    episode_store = runtime_ports.episode_store_factory(store)
    model_id, episode_requester = _reading_requesters(config, runtime_ports, reader_mode)
    scope = library_source_scope(
        client,
        config,
        context.date_ranges,
        asset_ids=context.event_asset_ids if context.special_event_id else None,
        accept_any_provenance=context.accept_any_provenance,
        forwarded_stand_ins=context.forwarded_stand_ins,
    )
    selection_request = EditorialSelectionRequest(
        scope=scope,
        owner_excluded_asset_ids=context.owner_excluded_asset_ids,
        owner_required_asset_ids=context.owner_required_asset_ids,
        primary_owner_id=_primary_owner_id(client, accounts),
    )

    source_snapshot = source_pool.sources
    source_snapshots = AttemptSourceSnapshots()
    evidence_provenance = AttemptEvidenceProvenance()
    # Every place a film can read is named here, once, and travels on the pictures (#1591).
    place_names = place_names_for(config)
    named = False

    def source_fetcher(requested_scope: SourceScope) -> Sequence[Asset | VideoClipInfo]:
        nonlocal named
        if not named:
            others = (*source_pool.context, *source_pool.companions)
            place_names.name(pictures_to_name(source_pool.selectable, others, config.trips))
            named = True
        source_snapshots.capture(
            source_snapshot,
            directory=backend._context.artifact_dir,
            scope=requested_scope,
            person_expression=context.person_expression,
            people=context.people,
            person_match=context.person_match,
            owner_excluded_asset_ids=context.owner_excluded_asset_ids,
        )
        return source_snapshot

    readings = AnnotationReadings(
        store=store, config=config, people=context_by_id, subjects=context.people
    )

    album_names = RunAlbumNames(
        client,
        record=lambda index: record_album_index(index, backend._context.artifact_dir),
        memo_path=config.cache.cache_path / ALBUM_MEMBERS_NAME,
    )

    def rule_episode_reader(prepared: Any) -> EpisodeReader:
        return RuleEpisodeReader(
            replace(
                readings,
                include_captions=False,
                # The refinement opens the videos it considers; without one nothing else will.
                include_clip_frames=not config.editorial.preparation.demands_models,
            ).reader(prepared),
            by_quality=True,
        )

    def text_episode_reader(prepared: Any) -> EpisodeReader:
        annotations = readings.reader(prepared)
        assert episode_requester is not None
        contract = annotations.contract

        def producer(prompt_version: str) -> EpisodeReadingProducer:
            return EpisodeReadingProducer(
                model_id=model_id,
                prompt_version=prompt_version,
                schema_version=TEXT_EPISODE_SCHEMA_VERSION,
                annotation_renderer_version=contract.renderer_version,
                annotation_versions=contract.producer_versions,
            )

        return CachedTextEpisodeReader(
            store=episode_store,
            producer=producer(TEXT_EPISODE_PROMPT_VERSION),
            annotations=annotations,
            requester=episode_requester,
            record_evidence=lambda episodes: evidence_provenance.capture(
                episodes, directory=backend._context.artifact_dir
            ),
            albums=album_names,
            served_by=producer(EARLIER_EPISODE_PROMPT_VERSION),
        )

    episode_reader_factory, demand = demand_reader_factory(
        rule_episode_reader,
        text_episode_reader,
        mode=reader_mode,
        on_demand=True,
    )

    evidence = EvidencePreparation(
        readings=readings,
        client=client,
        thumbnail_cache=thumbnail_cache,
        ports=runtime_ports,
        artifact_dir=lambda: backend._context.artifact_dir,
    )
    refinement = FilmPreparation(evidence) if config.editorial.preparation.demands_models else None
    known_edited = KnownEditedCache()

    # Reusing is_edited off the source pool itself, instead of a get_asset per
    # preview, keeps a cold year or a whole library's call count unchanged (#2114).
    def fetch_preview(asset_id: str) -> bytes | None:
        reader = runtime_ports.preview_reader(client, known_edited.for_pool(source_snapshot))
        return reader(asset_id)

    backend = ProductionPostCardBackend(
        config=config,
        context=context,
        people=people,
        thumbnail_cache=thumbnail_cache,
        store=store,
        bank_root=config.editorial.resolve_bank_root(config.cache.cache_path),
        ports=runtime_ports,
        fetch_preview=fetch_preview,
        download_original=getattr(client, "download_asset", None),
        attached_sources=lambda: source_snapshot,
        episode_demand=demand,
        prepare_refinement=refinement.refine if refinement else None,
        printed_near=_printed_near(client),
        album_names=album_names,
        document_ocr_text=document_ocr_port(client),
        face_boxes=(faces := ShotFaces(client)),
        known_faces=faces.known,
        with_faces=faces.with_boxes,
        bodies=FilmBodies(
            body_model_path(config.triage.encoder_path),
            store,
            lambda asset_id: (
                cached_preview_bytes(thumbnail_cache, asset_id) or fetch_preview(asset_id)
            ),
            faces.with_boxes,
        ),
        eyes=FilmFaces(
            store,
            lambda asset_id: (
                cached_preview_bytes(thumbnail_cache, asset_id) or fetch_preview(asset_id)
            ),
            faces.with_boxes,
        ),
    )

    def attempt_directory() -> Path:
        return backend._context.artifact_dir

    episode_requester = _recorded(episode_requester, "episodes", attempt_directory)
    planner = TextEditorialPlanner(
        selection_request=selection_request,
        source_dependencies=EditorialDependencies(
            source_fetcher=source_fetcher,
            record_copies=lambda folded: source_snapshots.freeze_copies(
                folded, directory=backend._context.artifact_dir
            ),
            preview_jpeg=lambda asset: cached_preview_bytes(thumbnail_cache, asset.id),
            same_recording=SameRecording(
                functools.partial(runtime_ports.fetch_playback_range, client)
            ),
            stack_of=_stack_reader(client, accounts),
        ),
        episode_reader_factory=episode_reader_factory,
        backend=backend,
    )
    runtime = RuntimeEditorialPlanner(
        planner,
        asset_ids=tuple(
            _asset(source).id
            for source in source_pool.selectable
            if scope.asset_ids is None or _asset(source).id in scope.asset_ids
        ),
        config=config,
        backend=backend,
    )

    runtime._prepare_annotations = refinement or evidence
    return runtime


def _stack_reader(client: Any, accounts: Sequence[str]) -> Callable[[], Mapping[str, str]]:
    """Member id -> stack primary, read once per run.

    A household reads every chosen account's stacks; a one-account run reads its own, so
    a default `generate` folds stacks as well (#2351).
    """
    if isinstance(client, AccessBoundClient):
        return lambda: client.stack_map(accounts)
    from immich_memories.api.stack_discovery import account_stack_map

    return functools.cache(lambda: account_stack_map(client, PRIMARY_ACCOUNT))


def build_smart_pipeline(
    client: SyncImmichClient,
    thumbnail_cache: ThumbnailCache,
    config: PipelineConfig | None = None,
    *,
    app_config: Config,
    editorial_context: EditorialRunContext,
    source_pool: EditorialSourcePool,
    dry_run: bool = False,
    editorial_ports: EditorialRuntimePorts | None = None,
) -> SmartPipeline:
    """Construct the shared pipeline while retaining its existing public patch seam."""
    from immich_memories.analysis.runtime.smart_pipeline import SmartPipeline

    planner = build_editorial_planner(
        client=client,
        config=app_config,
        thumbnail_cache=thumbnail_cache,
        context=editorial_context,
        source_pool=source_pool,
        dry_run=dry_run,
        ports=editorial_ports,
    )
    return SmartPipeline(config=config, planner=planner)
