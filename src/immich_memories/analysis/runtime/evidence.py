"""Film-time evidence: the annotation store a cut reads, and the preparation it waits on.

Split from `runtime.composition`, which composes the planner; this is the one stage of it that
talks to the producers and decides whether the cut may start.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, field
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any

from immich_memories.analysis.preparation.bounded_reads import ThreadClients
from immich_memories.analysis.reading.annotation_lines import StoredAnnotationLineReader
from immich_memories.analysis.runtime.ports import EditorialRuntimePorts, edited_by_id
from immich_memories.analysis.sources.window_context import FullEditorialSource
from immich_memories.operations.caption_origins import caption_origin_summary
from immich_memories.operations.cut_progress import StageUpdate
from immich_memories.people.context import PersonPromptContext
from immich_memories.security import write_secret_file

if TYPE_CHECKING:
    from immich_memories.cache.thumbnail_cache import ThumbnailCache
    from immich_memories.config.loader import Config
    from immich_memories.db import Store

logger = logging.getLogger(__name__)


class EditorialInputsRequired(RuntimeError):
    """Selection needs prepared annotation evidence before it can run."""

    def __init__(self, store: Store, *, detail: str = "") -> None:
        self.store = store
        super().__init__(
            f"Story-first selection needs prepared annotations in the store at {store.location}. "
            "Prepare this library's annotations first."
            + (f" Missing or unavailable: {detail}" if detail else "")
        )


@dataclass(frozen=True, slots=True)
class AnnotationReadings:
    """One annotation-line contract shared by episode reading and the source gate."""

    store: Store
    config: Config
    people: Mapping[str, PersonPromptContext]
    subjects: tuple[str, ...] = ()
    include_captions: bool = True
    # What sampling a video's frames said about it. A draft leaves it out: only a video some
    # earlier film opened has it.
    include_clip_frames: bool = True

    # One reader per prepared period: building it walks every candidate of the period, and a
    # film asks for it twice per round. It reads the store on each call, so it never goes stale.
    _readers: dict[int, tuple[Any, StoredAnnotationLineReader]] = field(
        default_factory=dict, init=False, repr=False, compare=False
    )

    def reader(self, prepared: Any) -> StoredAnnotationLineReader:
        held = self._readers.get(id(prepared))
        if held is not None and held[0] is prepared:
            return held[1]
        reader = self._new_reader(prepared)
        self._readers.clear()
        self._readers[id(prepared)] = (prepared, reader)
        return reader

    def _new_reader(self, prepared: Any) -> StoredAnnotationLineReader:
        editorial = self.config.editorial
        return StoredAnnotationLineReader(
            store=self.store,
            candidates=prepared.candidates,
            description_model=editorial.description_model if self.include_captions else None,
            head_versions=editorial.active_head_versions,
            pixel_producer_key=editorial.pixel_producer_key,
            people_context=self.people,
            subjects=self.subjects,
            include_clip_frames=self.include_clip_frames,
        )


def _log_preparation(result: Any) -> None:
    """Name the tier and what it cost, in the terminal, on the machine that paid for it.

    A wall-clock total cannot tell a self-hoster which producer their box cannot
    afford, and the artifact holding the same numbers is inside the attempt tree.
    """
    motion_missing = sum(
        len(ids) for key, ids in result.missing_by_producer.items() if key.startswith("motion:")
    )
    if motion_missing:
        logger.warning("Motion unavailable for %d clips; using plain clip facts", motion_missing)
    service = result.service_rates()
    rates = " ".join(
        f"{stage} {seconds:.3f}s/pic"
        + (f" ({service[stage]:.3f}s of it in the service)" if stage in service else "")
        for stage, seconds in sorted(result.stage_rates().items())
    )
    logger.info(
        "preparation depth=%s: %d pictures requested%s",
        result.tier,
        result.requested,
        f"; {rates}" if rates else "; nothing to produce",
    )
    if origins := caption_origin_summary(result.caption_provenance):
        logger.info("%s", origins)


@dataclass(frozen=True, slots=True)
class EvidencePreparation:
    """Produce every annotation the story-first read needs, then gate screen documents."""

    readings: AnnotationReadings
    client: FullEditorialSource
    thumbnail_cache: ThumbnailCache
    ports: EditorialRuntimePorts
    artifact_dir: Callable[[], Path]
    report_name: str = "preparation"
    inspect_clips: bool = True

    def __call__(
        self,
        prepared: Any,
        on_stage: Callable[[StageUpdate], None] | None,
        reach: frozenset[str],
    ) -> dict[str, Any]:
        result = self._produce(prepared, on_stage, reach)
        _log_preparation(result)
        write_secret_file(
            self.artifact_dir() / f"{self.report_name}.private.json",
            json.dumps(
                asdict(result)
                | {
                    "seconds_per_picture": result.stage_rates(),
                    "requested_asset_ids": sorted(reach),
                },
                ensure_ascii=False,
                indent=2,
            ),
        )
        unservable: dict[str, Any] = dict(result.unservable_sources) | dict(result.dropped_sources)
        if unservable:
            logger.warning(
                "%d of %d sources leave the film: %s",
                len(unservable),
                result.requested,
                "; ".join(sorted(set(unservable.values()))),
            )
        if not result.complete:
            missing = ", ".join(
                f"{key}: {len(ids)}" for key, ids in result.missing_by_producer.items()
            )
            # A count of missing facts is a symptom. When a producer refused --
            # no model, no endpoint -- its own sentence says why, so it goes in
            # the message rather than only into preparation.private.json.
            raise EditorialInputsRequired(
                self.readings.store,
                detail="; ".join(filter(None, (missing, *result.producer_failures))),
            )
        readable = tuple(a for a in prepared.candidate_ids if a in reach and a not in unservable)
        if not readable:
            return unservable
        return unservable | self._screen_documents(prepared, readable)

    def _produce(
        self, prepared: Any, on_stage: Callable[[StageUpdate], None] | None, reach: frozenset[str]
    ) -> Any:
        from immich_memories.analysis.preparation.acquire import prepare_editorial_annotations
        from immich_memories.analysis.preparation.scene_prints import scene_prints_path
        from immich_memories.operations.cut_progress import StageProgressWriter

        config = self.readings.config
        batch_size = config.editorial.preparation.batch_size
        # The sentence and the numbers are published together, on one throttle,
        # so a watcher never sees a bar disagreeing with the row above it.
        live = StageProgressWriter(self.artifact_dir, scope=self.report_name)
        last_published: tuple[str, int, int] | None = None
        last_seen = 0
        last_published_at = 0.0

        def progress(stage: str, done: int, total: int) -> None:
            nonlocal last_published, last_seen, last_published_at
            now = time.monotonic()
            if last_published == (stage, done, total):
                return
            reset = done < last_seen
            last_seen = done
            if (
                last_published is not None
                and (stage, total) == (last_published[0], last_published[2])
                and done not in {0, total}
                and not reset
                and 0 <= done - last_published[1] < batch_size
                and now - last_published_at < 2.0
            ):
                return
            last_published = (stage, done, total)
            last_published_at = now
            if on_stage is not None:
                on_stage(live.publish(stage, done, total))

        prepare = self.ports.prepare_annotations or prepare_editorial_annotations
        captured = getattr(prepared, "preparation_sources", {})
        assets = tuple(
            captured.get(c.asset_id, c.source) for c in prepared.candidates if c.asset_id in reach
        )
        known_edited = edited_by_id(assets)
        # Preview and face reads overlap, each worker thread on its own client (#2711).
        clients = ThreadClients(self.client) if ThreadClients.available(self.client) else None
        reader = clients.current if clients is not None else lambda: self.client
        try:
            return prepare(
                assets=assets,
                store=self.readings.store,
                thumbnail_cache=self.thumbnail_cache,
                preparation_config=config.editorial.preparation,
                triage_config=config.triage,
                head_versions=config.editorial.active_head_versions,
                inference_config=config.inference,
                llm_config=config.llm,
                description_model=config.editorial.description_model,
                pixel_producer_key=config.editorial.pixel_producer_key,
                fetch_preview=lambda asset_id: self.ports.preview_reader(reader(), known_edited)(
                    asset_id
                ),
                fetch_faces=lambda asset_id: self.ports.fetch_faces(reader(), asset_id),
                read_playback=partial(self.ports.fetch_playback_range, self.client),
                progress=progress,
                on_asset=live.note_asset,
                inspect_clips=self.inspect_clips,
                acquire_motion=False,
                read_workers=config.analysis.download_workers if clients is not None else 1,
                # The heads pass banks each pack as the print this film's selection reads.
                scene_prints=scene_prints_path(
                    config.editorial.resolve_bank_root(config.cache.cache_path)
                ),
            )
        finally:
            if clients is not None:
                clients.close()

    def _screen_documents(self, prepared: Any, readable: tuple[str, ...]) -> dict[str, Any]:
        from immich_memories.analysis.reading.source_gate import (
            SCREEN_DOCUMENT_GATE_VERSION,
            screen_document_rejections,
        )

        batch = self.readings.reader(prepared).lines_for(readable)
        if batch.missing_asset_ids:
            raise EditorialInputsRequired(
                self.readings.store,
                detail=f"{len(batch.missing_asset_ids)} unreadable annotation lines; "
                + "; ".join(batch.warnings),
            )
        write_secret_file(
            self.artifact_dir() / Path(self.report_name).parent / "captions.private.json",
            json.dumps(
                {line.asset_id: line.description for line in batch.lines if line.description},
                ensure_ascii=False,
            ),
        )
        exclusions: dict[str, Any] = screen_document_rejections(
            batch, protected=prepared.owner_required_asset_ids, starred=prepared.starred_ids
        )
        write_secret_file(
            self.artifact_dir() / Path(self.report_name).parent / "source-gate.private.json",
            json.dumps(
                {"version": SCREEN_DOCUMENT_GATE_VERSION, "excluded": exclusions},
                ensure_ascii=False,
                indent=2,
            ),
        )
        return exclusions
