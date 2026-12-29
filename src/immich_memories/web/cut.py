"""One saved cut for the review workspace: the storyboard, the rules' path and the model's record."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from immich_memories.analysis.corpus.trace import Trace
from immich_memories.api.models import Asset, AssetType
from immich_memories.config.loader import Config
from immich_memories.db import open_store
from immich_memories.operations.candidate_fates import CandidateFates
from immich_memories.operations.caption_origins import read_captions
from immich_memories.operations.cut_review import model_polish_ran, read_cut_decisions
from immich_memories.operations.cut_revisions import (
    CutEdits,
    CutRevision,
    RevisionRefused,
    added_hold,
    pool_assets,
    read_revisions,
    save_revision,
)
from immich_memories.operations.film_storyboard import cut_storyboard, title_extras_of
from immich_memories.operations.reader_words import stage_words
from immich_memories.operations.run_index import attempt_dir_for_run
from immich_memories.operations.story_view import StoryEntry, read_story_view
from immich_memories.operations.storyboard import (
    Shot,
    Storyboard,
    moment_alternatives,
    read_storyboard,
    source_intervals,
)
from immich_memories.tracking.run_database import RunDatabase
from immich_memories.web.dependencies import current_config
from immich_memories.web.schemas import (
    Alternative,
    Cut,
    CutShot,
    ModelDecision,
    Revision,
    RevisionEdits,
    SelectionPath,
    Story,
    StoryCarrier,
    StoryLength,
    StoryPart,
)
from immich_memories.web.suggestions import reason_text

router = APIRouter(prefix="/api/v1/runs", tags=["cut"])


def _selection(trace: Trace | None, asset_id: str) -> SelectionPath | None:
    if trace is None:
        return None
    story = trace.story_of(asset_id)
    return SelectionPath(
        facts=story.facts,
        passed=[stage_words(stage) for stage in story.survived],
        left_out_at=stage_words(story.dropped_at) if story.dropped_at else None,
        left_out_because=story.reason,
        kept_at=stage_words(story.admitted_at) if story.admitted_at else None,
    )


@dataclass(frozen=True)
class _Evidence:
    """Everything the attempt recorded that the review explains a shot with."""

    decisions: dict[str, dict[str, str | int]]
    intervals: dict[str, tuple[float, float]]
    fates: CandidateFates
    siblings: dict[str, list[str]]
    captions: dict[str, str]

    def facts(self, asset_id: str) -> str:
        return self.fates.trace.clips.get(asset_id, "") if self.fates.trace else ""


def _recorded(interval: tuple[float, float] | None, fallback: float) -> float:
    return round(interval[1] - interval[0], 2) if interval else fallback


def _shot(position: int, shot: Shot, evidence: _Evidence) -> CutShot:
    decision = evidence.decisions.get(shot.asset_id)
    return CutShot(
        asset_id=shot.asset_id,
        position=position,
        start=shot.start,
        seconds=shot.seconds,
        taken=shot.taken,
        day=shot.day,
        new_day=shot.new_day,
        chapter=shot.chapter,
        story_key=shot.story_key,
        story_title=shot.story_title,
        moment=shot.moment,
        reason=shot.reason,
        caption=evidence.captions.get(shot.asset_id, ""),
        motion=shot.motion,
        together=shot.together,
        shared_with=list(shot.shared_with),
        recorded_seconds=_recorded(evidence.intervals.get(shot.asset_id), shot.seconds),
        source_interval=evidence.intervals.get(shot.asset_id) if shot.motion else None,
        selection=_selection(evidence.fates.trace, shot.asset_id),
        model=ModelDecision.model_validate(decision) if decision else None,
        alternatives=[
            Alternative(
                asset_id=asset,
                facts=evidence.facts(asset),
                fate=evidence.fates.describe(asset),
                fate_text=reason_text(evidence.fates.describe(asset)),
            )
            for asset in evidence.siblings.get(shot.asset_id, ())
        ],
    )


@router.get("/{run_id}/cut", response_model=Cut)
def read_cut(run_id: str, config: Annotated[Config, Depends(current_config)]) -> Cut:
    """The cut in the order it plays, each shot with every reason the run recorded for it."""
    store = open_store(config)
    attempt = attempt_dir_for_run(run_id, store=store)
    run = RunDatabase(store).get_run(run_id)
    board = (
        cut_storyboard(store, run, attempt, title_extras=title_extras_of(config, attempt))
        if attempt
        else None
    )
    if attempt is None or board is None:
        raise HTTPException(404, "This run left no saved cut.")
    evidence = _Evidence(
        decisions=read_cut_decisions(attempt),
        intervals=source_intervals(attempt),
        fates=CandidateFates.read(attempt, board),
        siblings=moment_alternatives(attempt),
        captions=read_captions(attempt, [shot.asset_id for shot in board.shots]),
    )
    return Cut(
        run_id=run_id,
        thesis=board.thesis,
        content_seconds=board.total_seconds,
        content_budget_seconds=board.content_budget_seconds,
        film_seconds=board.film_seconds,
        model_polish=model_polish_ran(attempt),
        captions_read=bool(evidence.captions),
        shots=[_shot(index, shot, evidence) for index, shot in enumerate(board.shots, 1)],
    )


def _story_part(entry: StoryEntry) -> StoryPart:
    return StoryPart(
        key=entry.key,
        title=entry.title,
        weight=entry.weight,
        purpose=entry.purpose,
        granted=entry.granted,
        day=entry.day,
        funded_by=entry.funded_by,
        sparse_quality_reason=entry.sparse_quality_reason,
        carriers=[
            StoryCarrier(
                asset_id=carrier.asset_id,
                seconds=carrier.seconds,
                taken=carrier.taken,
                reason=carrier.reason,
                motion=carrier.motion,
            )
            for carrier in entry.carriers
        ],
    )


@router.get("/{run_id}/story", response_model=Story)
def read_story(run_id: str, config: Annotated[Config, Depends(current_config)]) -> Story:
    """The stories the cut tells, heaviest first, each with the pictures that carry it."""
    view = read_story_view(_attempt(config, run_id))
    if view is None:
        raise HTTPException(404, "This run left no saved cut.")
    length = view.duration
    return Story(
        thesis=view.thesis,
        preparation=view.preparation,
        duration=StoryLength(**vars(length)) if length else None,
        stories=[_story_part(entry) for entry in view.stories],
    )


def _attempt(config: Config, run_id: str) -> Path:
    attempt = attempt_dir_for_run(run_id, store=open_store(config))
    if attempt is None:
        raise HTTPException(404, "This run left no saved cut.")
    return attempt


def _addition(asset: Asset, board: Storyboard) -> CutShot:
    """An added picture as a shot: the hold the renderer gives it, a video's from its start.

    Where it lands in the film is the client's to place, by when it was taken.
    """
    seconds, motion = added_hold(((shot.seconds, shot.motion) for shot in board.shots), asset)
    taken = asset.local_taken_at.isoformat()
    # A Live Photo's motion is stitched at render time; only a video has a source range to trim.
    trimmable = asset.type == AssetType.VIDEO
    return CutShot(
        asset_id=asset.id,
        position=0,
        start=0.0,
        seconds=seconds,
        taken=taken,
        day=taken[:10],
        new_day=False,
        chapter="",
        story_key="",
        story_title="",
        moment="",
        reason="",
        motion=motion,
        recorded_seconds=seconds,
        source_interval=(0.0, seconds) if trimmable else None,
        selection=None,
        model=None,
        alternatives=[],
    )


def _additions(attempt: Path, revisions: list[CutRevision]) -> dict[str, CutShot]:
    """The pictures these revisions add, as shots in capture order; never the rest of the pool."""
    wanted = {asset for revision in revisions for asset in revision.edits.added}
    board = read_storyboard(attempt) if wanted else None
    if board is None:
        return {}
    pool = pool_assets(attempt)
    found = sorted(
        (pool[asset] for asset in wanted if asset in pool),
        key=lambda asset: (asset.file_created_at, asset.id),
    )
    return {asset.id: _addition(asset, board) for asset in found}


def _revision(revision: CutRevision, additions: dict[str, CutShot]) -> Revision:
    return Revision(
        number=revision.number,
        created_at=revision.created_at,
        content_seconds=revision.content_seconds,
        removed=list(revision.edits.removed),
        segments=dict(revision.edits.segments),
        swaps=dict(revision.edits.swaps),
        added=list(revision.edits.added),
        additions=[shot for asset, shot in additions.items() if asset in revision.edits.added],
    )


@router.get("/{run_id}/revisions", response_model=list[Revision])
def list_revisions(
    run_id: str, config: Annotated[Config, Depends(current_config)]
) -> list[Revision]:
    """Every saved revision of this cut, oldest first, each with the pictures it adds."""
    attempt = _attempt(config, run_id)
    revisions = read_revisions(attempt)
    additions = _additions(attempt, revisions)
    return [_revision(revision, additions) for revision in revisions]


@router.post("/{run_id}/revisions", response_model=Revision, status_code=201)
def create_revision(
    run_id: str, edits: RevisionEdits, config: Annotated[Config, Depends(current_config)]
) -> Revision:
    """Keep the owner's edits as the next revision; 422 names the edit that would not render."""
    attempt = _attempt(config, run_id)
    try:
        revision = save_revision(
            attempt,
            CutEdits(
                removed=tuple(edits.removed),
                segments=edits.segments,
                swaps=edits.swaps,
                added=tuple(edits.added),
            ),
        )
    except RevisionRefused as refusal:
        raise HTTPException(422, str(refusal)) from refusal
    return _revision(revision, _additions(attempt, [revision]))
