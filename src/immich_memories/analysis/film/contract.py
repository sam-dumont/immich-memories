"""Conserved inputs and replaceable effects of the structure planner."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import chain
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from immich_memories.analysis.audience.shareability import LEVELS, SHAREABLE
from immich_memories.analysis.clips.motion_outcomes import MotionOutcomeReplay
from immich_memories.analysis.corpus.records import InsightEvidence
from immich_memories.analysis.facts.clearest_face import FaceView, no_faces
from immich_memories.analysis.film.intent import EditorialIntent, build_editorial_intent
from immich_memories.analysis.reading.annotation_lines import AssetAnnotationLine
from immich_memories.analysis.reading.case import Case
from immich_memories.analysis.reading.people_identities import EditorialPeople
from immich_memories.api.models import Asset
from immich_memories.config.loader import Config
from immich_memories.processing.editorial_timing import EditorialTimingPolicy
from immich_memories.processing.shot_layout import FilmScreen
from immich_memories.security import write_secret_file

if TYPE_CHECKING:
    from immich_memories.analysis.audience.laya_reader import LayaReader
    from immich_memories.analysis.clips.window_placing import Moments
    from immich_memories.analysis.polish.layer import ThinPolish
    from immich_memories.analysis.selection.story_planner import StorySelection
    from immich_memories.analysis.stories.event_story import PrintedNear
    from immich_memories.analysis.stories.rule_reader import RuleStructureReader
    from immich_memories.analysis.structure.face_search import Eyes
    from immich_memories.analysis.structure.group_material import GroupMaterial
    from immich_memories.analysis.structure.person_search import Bodies
    from immich_memories.db import Store
    from immich_memories.photos.burst_dedup import BurstDeduplicator


class StructureJudge(Protocol):
    calls: list[dict[str, Any]]

    def ask(
        self,
        stage: str,
        prompt: str,
        max_tokens: int = 260,
        *,
        json_object: bool = False,
        json_fields: tuple[str, ...] = (),
        json_empty_array_pairs: tuple[tuple[str, str], ...] = (),
        accepts: Callable[[str], bool] | None = None,
    ) -> str: ...

    def record_failure(self, stage: str, record: Mapping[str, Any]) -> None:
        """Keep a stage's exhausted recovery beside that stage's recorded calls."""


def _check_render_timing(render_timing: EditorialTimingPolicy | None, case: Case) -> None:
    if render_timing is not None and (
        not isinstance(render_timing, EditorialTimingPolicy)
        or render_timing.target_seconds != case.target_seconds
        or render_timing.memory_type != case.product
    ):
        raise ValueError("Rendering policy disagrees with the captured memory")


def _check_wall_membership(
    wall_bytes: bytes,
    moment_asset_ids: Mapping[str, tuple[str, ...]],
    assets: Mapping[str, Asset],
    *,
    allow_empty_moments: bool = False,
) -> list[str]:
    from immich_memories.analysis.reading.wall_rows import read_wall_index

    aliases, _ = read_wall_index(wall_bytes)
    if tuple(moment_asset_ids) != aliases:
        raise ValueError("captured asset membership must follow the complete wall alias order")
    members = list(chain.from_iterable(moment_asset_ids.values()))
    # Capture always demands a nonempty moment: any gap there is a real defect. Only the
    # deliberate people-condition narrowing after capture (#1954) may leave one empty,
    # for chronology and context; the wall still names it, it just contributes no carrier.
    if not allow_empty_moments and any(not ids for ids in moment_asset_ids.values()):
        raise ValueError("captured moments need unique, nonempty selectable membership")
    if len(members) != len(set(members)):
        raise ValueError("captured moments need unique selectable membership")
    if not set(members).issubset(assets):
        raise ValueError("captured wall selects assets absent from its source evidence")
    return members


def _check_companions(companion_assets: Mapping[str, Asset], assets: Mapping[str, Asset]) -> None:
    linked = {asset.live_photo_video_id for asset in assets.values() if asset.is_live_photo}
    if any(
        key not in linked or key != asset.id or not asset.is_video
        for key, asset in companion_assets.items()
    ):
        raise ValueError("captured companion metadata must describe a declared attached video")


def _check_case_scope(case: Case, assets: Mapping[str, Asset]) -> None:
    # Who is in a picture was settled by the fetch, strictly per picture (`sources/person_presence.py`,
    # #1954); every admitted asset already satisfies the people condition, so there is nothing
    # left to re-check here.
    if case.special_event_id is not None and not set(assets).issubset(case.event_asset_ids):
        raise ValueError("captured source exceeds exact special event membership")


def _check_contract(case: Case, intent: EditorialIntent) -> None:
    if case.product != intent.product:
        raise ValueError("captured product and editorial contract disagree")
    if (case.pool_subject is not None) != intent.pool_is_subject:
        raise ValueError("captured subject pool and editorial contract disagree")
    if case.product == "special_day":
        expected = build_editorial_intent(
            case.product,
            case.ranges,
            brief=case.brief,
            people=case.people,
            event_admission=case.event_admission,
        )
        if intent.prompt_block() != expected.prompt_block():
            raise ValueError("special event admission and editorial contract disagree")


@dataclass(frozen=True)
class EpisodeReadingCard:
    """One canonical episode's banked meaning, carried on every moment it covers.

    The wall row truncates the same meaning to 96 characters; this keeps the whole
    reading and the representatives it named, so the story read never re-reads captions.
    """

    episode_id: str
    evidence_key: str
    what_happened: str
    representative_asset_ids: tuple[str, ...]
    cache_hit: bool


@dataclass(frozen=True)
class StructurePlanningInput:
    """All evidence is captured before planning; source IDs never enter model prompts."""

    case: Case
    intent: EditorialIntent
    config: Config
    wall_bytes: bytes
    moment_asset_ids: Mapping[str, tuple[str, ...]]
    assets: Mapping[str, Asset]
    annotations: Mapping[str, str]
    gps: Mapping[str, tuple[float, float]]
    pixel_facts: Mapping[str, tuple[float, float]]
    shareability_flags: Mapping[str, tuple[Any, ...]]
    motion_residuals: Mapping[str, dict[str, Any]]
    lineage: Mapping[str, Any]
    bank_dir: Path
    artifact_dir: Path
    # The per-asset fact bank: where a cut's own measurements are read from and written back.
    store: Store | None = None
    # What a cut already measured of each clip's speech; a missing clip is not measured.
    speech_regions: Mapping[str, tuple[tuple[float, float], ...]] = field(default_factory=dict)
    motion_outcome_replay: MotionOutcomeReplay | None = None
    prior_plan: Mapping[str, Any] | None = None
    prior_plan_ref: Path | None = None
    allow_live_motion: bool = True
    # The film's sharing level (`audience.shareability.LEVELS`): who may watch it.
    audience: str = "family"
    audience_annotations: Mapping[str, AssetAnnotationLine] = field(default_factory=dict)
    # Canonical support is private context, separate from the prompt-serialized reading.
    # A cited source need not be selectable in the current request.
    period_evidence: tuple[InsightEvidence, ...] = ()
    # The banked 90-minute episode reading behind each moment alias; the story read pages
    # over these instead of over every caption of the period.
    episode_readings: Mapping[str, EpisodeReadingCard] = field(default_factory=dict)
    # Attached evidence is separate from selectable primaries and canonical context.
    companion_assets: Mapping[str, Asset] = field(default_factory=dict)
    # What the detectors banked about each attached clip. A clip has no annotation line --
    # nothing describes it and nothing selects it -- so the audience gate reads its heads
    # from the bank instead. Empty is what every clip carried before one was ever read.
    companion_detectors: Mapping[str, Mapping[str, str]] = field(default_factory=dict)
    # The frame head's reading of each Live Photo clip (`clip_frames`): a clip that often
    # misses its subject plays as its still. Empty is what every clip carried before.
    clip_frames: Mapping[str, str] = field(default_factory=dict)
    # Owner ticks after a cut: admitted after the read, so no prompt or digest input changes.
    owner_required_asset_ids: tuple[str, ...] = ()
    render_timing: EditorialTimingPolicy | None = None
    # The film's canvas and look, so selection counts shared slots once (#2468). None counts
    # every shot's seconds, as selection always did.
    film_screen: FilmScreen | None = None
    # The people registry's facts and links, so a film about people can tell who is close to them
    # rather than to the owner. None reads as it always did: every relation is the owner's.
    people: EditorialPeople | None = None
    # Set only by the people-condition narrowing that runs after capture (#1954): lets a
    # moment emptied of every violating candidate pass with nothing selectable, while a
    # freshly captured source still demands every moment hold something.
    allow_empty_moments: bool = False
    # Set for the look beside a finished film (`StructurePlanningResult.look_beside`): the
    # pictures its effects have in mind, often none. None while a film is being selected.
    extra_pictures: tuple[str, ...] | None = None
    # What else that look is for: the runs through time the film may have, and its subjects.
    looks_for: frozenset[str] = frozenset()

    @property
    def bank_store(self) -> Store:
        """Where the library's banks live: this run's store, else the configured one."""
        if self.store is not None:
            return self.store
        from immich_memories.db import open_store

        return open_store(self.config)

    def __post_init__(self) -> None:
        _check_render_timing(self.render_timing, self.case)
        _check_wall_membership(
            self.wall_bytes,
            self.moment_asset_ids,
            self.assets,
            allow_empty_moments=self.allow_empty_moments,
        )
        _check_companions(self.companion_assets, self.assets)
        _check_case_scope(self.case, self.assets)
        _check_contract(self.case, self.intent)
        if not isinstance(self.allow_live_motion, bool):
            raise ValueError("Live motion request must be boolean")
        if self.audience not in LEVELS:
            raise ValueError("unknown structure export audience")
        if self.audience == SHAREABLE and not self.config.editorial.preparation.demands_models:
            # Refusing outright, rather than clearing what nothing looked at. The gate
            # may only tighten, and this tier has no detector evidence to tighten on.
            raise ValueError(
                "a shareable export needs the detector evidence the "
                f"{self.config.editorial.preparation.tier} preparation tier does not produce"
            )


@dataclass(frozen=True)
class RulesDraft:
    """The completed NAS cut and its story, carried into refinement without reallocating."""

    selection: StorySelection
    carriers: list[dict[str, Any]]
    removed: list[dict[str, Any]]
    tiers: dict[str, int]
    reasons: dict[str, str]
    collapsed_favourites: tuple[dict[str, Any], ...] = ()
    # What its trim took of each shot, which the refined film's trim can hand back.
    given: tuple[Any, ...] = ()


@dataclass(frozen=True)
class StructurePlannerPorts:
    judge: StructureJudge
    thumbnail_hash: Callable[[str], str | None]
    resolve_motion: (
        Callable[[list[dict[str, Any]]], tuple[list[dict[str, Any]], dict[str, Any]]] | None
    ) = None
    # Where inside each kept video its hold sits (#1949); None keeps every video's opening.
    resolve_windows: Callable[[list[dict]], list[dict]] | None = None
    # What a video shows, half second by half second: which one of a moment plays.
    moments: Moments | None = None
    resolve_speech: Callable[[list[dict]], list[dict]] | None = None
    thumbnail_metrics: Callable[[], Mapping[str, Any]] | None = None
    observe_story_motion: Callable[[Mapping[str, Any]], str] | None = None
    story_motion_metrics: Callable[[], Mapping[str, Any]] | None = None
    rules: RuleStructureReader | None = None
    # Set when the model polishes a rules draft instead of planning the film: the reader above
    # builds the draft with no model and this reads the finished cut once.
    thin: ThinPolish | None = None
    # Measured Live companion clock offsets for content-aligned stitch joins
    # (#1012); None keeps the metadata plan. The draft never asks it: only the
    # bursts the cut keeps are measured, and production banks every answer.
    clock_offsets: Callable[[Sequence[str]], list[float | None] | None] | None = None
    # Original-byte presentation proof, asked only about retained Live carriers.
    live_source_integrity: Callable[[Sequence[str]], Mapping[str, dict]] | None = None
    # A frame's scene print (`preparation.scene_prints`), so the final review reads the scene a
    # cut repeats and not only the frame; None reads the cached hash alone.
    scene_print: Callable[[str], Any] | None = None
    # The local Laya model answering the audience check's activity question
    # (`editorial.laya_audience`); None leaves sharing to the heads and rules.
    laya: LayaReader | None = None
    draft: RulesDraft | None = None
    # Immich's OCR over the screens and documents near a moment, for the no-model reader's event
    # corroboration (`stories.event_story`); None when the run cannot search Immich.
    printed_near: PrintedNear | None = None
    # This asset's OCR text, read through whichever Immich account owns it; corroborates a
    # photographed ID or document the carrier eligibility heads alone cannot tell from a
    # legitimate record (#2062). The second argument is whether the frame head already
    # says this frame is document-like: True bypasses the bulk-search narrowing, since an
    # MRZ or card number can never be found by keyword search. None when the server
    # predates OCR reads (2.2) or a read failed; a missing or unreadable asset answers
    # None, not an error.
    document_ocr_text: Callable[[str, bool], str | None] | None = None
    prepare_candidates: Callable[[Sequence[Mapping[str, Any]]], bool] | None = None
    refine: (
        Callable[
            [StructurePlanningInput, RulesDraft],
            tuple[StructurePlanningInput, StructurePlannerPorts],
        ]
        | None
    ) = None

    burst_deduplicator: BurstDeduplicator | None = None
    # Whether a picture's preview is a collage's page of tiles (`corpus.collages`); None reads
    # no preview for it.
    composed: Callable[[str], bool] | None = None
    # Where the faces sit in a picture (`processing.shot_faces.ShotFaces`), for the shared
    # slots selection decides; None decides them without faces.
    face_boxes: Callable[[Asset], tuple[tuple[float, float, float, float], ...]] | None = None
    # How clearly a picture shows its people (`preparation.face_views`), for the choice between
    # shots of one moment. By default, faces do not decide.
    face_view: Callable[[str], FaceView] = no_faces
    # What a picture's subject says about its sharpness, one of the readings of
    # `preparation.subject_sharpness`; None takes the whole frame's word.
    subject_reading: Callable[[Asset], str] | None = None
    # Where people stand on a photo (`runtime.film_bodies`), for a run of the film's person; None
    # looks for none.
    bodies: Bodies | None = None
    # Where their eyes are (`runtime.film_faces`), for a run of their face through time; None looks
    # for none.
    eyes: Eyes | None = None
    # A picture with its face boxes and whose they are (`processing.shot_faces.ShotFaces`), to know
    # where a group can show it; None plans groups without asking.
    with_faces: Callable[[Asset], Asset] | None = None
    # The display check compares pictures the film has already read. It never requests one.
    cached_preview: Callable[[str], bytes | None] | None = None


# Opens the readers an edit uses, for one source.
OpenPorts = Callable[[StructurePlanningInput], StructurePlannerPorts]


@dataclass(frozen=True)
class StructurePlanningResult:
    plan: dict[str, Any]
    contract: str
    selection_sheet: str
    summary: dict[str, Any]
    draft: RulesDraft | None = None
    # Finds what groups can be made of around this finished film. It takes the pictures the
    # effects have in mind, what else to look for, and what opens the readers again: the film's own are closed by then.
    look_beside: Callable[[tuple[str, ...], frozenset[str], OpenPorts], GroupMaterial] | None = None

    def write(self, output: Path) -> None:
        """Keep the same private artifacts for product runs and sealed evaluations."""
        output.mkdir(parents=True, exist_ok=True, mode=0o700)
        write_secret_file(
            output / "plan.private.json", json.dumps(self.plan, indent=2, default=str)
        )
        write_secret_file(output / "contract.private.txt", self.contract)
        write_secret_file(output / "selection-sheet.private.md", self.selection_sheet)
