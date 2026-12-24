"""Acquire the accepted annotation producers before any story selection calls."""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any, cast

import sqlalchemy as sa

from immich_memories.analysis.captions.contract import DESCRIPTION_MODEL
from immich_memories.analysis.captions.identity import llm_caption_identity
from immich_memories.analysis.captions.outcomes import cached_preview
from immich_memories.analysis.captions.requests import CaptionServerBusy, prepare_captions
from immich_memories.analysis.clips.video_motion import (
    STAGE as VIDEO_MOTION,
)
from immich_memories.analysis.clips.video_motion import (
    bank_video_motion,
    videos_owing_motion,
)
from immich_memories.analysis.facts.clip_frames import (
    CLIP_FRAMES_HEAD,
    CLIP_FRAMES_VERSION,
)
from immich_memories.analysis.facts.subject_framing import FaceBox
from immich_memories.analysis.llm.providers import resolved_llm_config
from immich_memories.analysis.preparation.bounded_reads import read_each
from immich_memories.analysis.preparation.detector_frames import DetectorFrames
from immich_memories.analysis.preparation.detectors import prepare_detectors
from immich_memories.analysis.preparation.edits import (
    edited_preview_targets,
    ids_owing_faces,
    owing_flipped_edits,
)
from immich_memories.analysis.preparation.heads import (
    PUBLIC_STAGE,
    prepare_clip_frames,
    prepare_heads,
)
from immich_memories.analysis.preparation.model_facts import (
    CLIP_COMPANION,
    acquire_clip_companions,
    acquire_model_facts,
    carry_still_exposure,
    deferred_exposure,
)
from immich_memories.analysis.preparation.motion_lines import (
    MotionScope,
    MotionSource,
    motion_producer,
    playback_sampler,
    prepare_motion_lines,
    seat_asker,
)
from immich_memories.analysis.preparation.pixels import (
    PRODUCER_KEY,
    measured_rows,
    refresh_threshold,
    remember_pixels,
)
from immich_memories.analysis.preparation.previews import (
    PREVIEW_UNAVAILABLE,
    PreviewUnusable,
    ensure_preview,
    preview_refused,
)
from immich_memories.analysis.preparation.remote import prepare_remote_facts
from immich_memories.analysis.preparation.remote_facts import RemoteFactsError
from immich_memories.api.access_clients import AccountReadFailed
from immich_memories.api.models import Asset
from immich_memories.config.models.editorial_preparation import EditorialPreparationConfig
from immich_memories.config.models.inference import InferenceConfig
from immich_memories.config.models.llm import LLMConfig
from immich_memories.config.models.triage import TriageConfig
from immich_memories.db import Store
from immich_memories.db.tables import pixel_facts_thresholds
from immich_memories.operations.cancellation import check_cancelled as current_check_cancelled
from immich_memories.process_scratch import active_scratch
from immich_memories.processing.memory_budget import available_cpus
from immich_memories.store.caption_provenance import CaptionOrigin, origins_for
from immich_memories.store.caption_selection import caption_claims
from immich_memories.store.editorial_preparation import (
    edited_mismatch_ids,
    faces_unread,
    forget_edited_facts,
    heads_missing_for,
    missing_facts,
    remember_assets,
    remember_faces,
)
from immich_memories.tracking import timing

logger = logging.getLogger(__name__)

# What a local reader raises when one picture's bytes do not decode. Anything else (a
# missing library, a bug) is the producer failing, and it still stops the run.
_UNREADABLE_PICTURE = (OSError, ValueError)


@dataclass(frozen=True)
class PreparationResult:
    """What preparation produced, what is still owed, and which pictures left the film.

    A picture whose producer answered but left it without a demanded fact (a preview
    that is not a picture, pixel facts or a head row its reader could not decode) drops
    out of the film with its reason in ``dropped_sources``; the run goes on. A producer
    that could not be reached or could not run (Immich unreachable or answering 5xx, the
    captioner down or timing out, a model that will not load) stays in ``failures`` and
    blocks selection: that is unfinished work the next run picks up. Unavailable
    captions are accounted failures.

    ``tier`` names which producers this run asked for. A producer the tier does not
    demand is absent from ``missing_by_producer`` entirely, so it can neither block
    the cut nor be mistaken later for one that was asked for and failed.
    """

    requested: int
    missing_by_producer: Mapping[str, tuple[str, ...]]
    failures: Mapping[str, str]
    produced: Mapping[str, int] = field(default_factory=dict)
    tier: str = "full"
    seconds_by_stage: Mapping[str, float] = field(default_factory=dict)
    pictures_by_stage: Mapping[str, int] = field(default_factory=dict)
    # What another machine charged itself for a stage that ran there. Wall clock
    # minus this is the wire and the waiting, which is what a remote pass is
    # usually spending, and the only number that says which to go and fix.
    service_seconds_by_stage: Mapping[str, float] = field(default_factory=dict)
    # The distinct caption origins behind this run's captions, largest group
    # first, with only the assets outside that group named one by one.
    caption_provenance: Mapping[str, object] = field(default_factory=dict)
    # Sources Immich itself will not serve, with the reason, one entry each.
    # They are named here rather than counted as a gap in every producer that
    # depends on a preview, because no rerun of any producer can fix them.
    unservable_sources: Mapping[str, str] = field(default_factory=dict)
    # Bytes, requests and model calls a stage paid for, where pictures are not the cost.
    transfer_by_stage: Mapping[str, Mapping[str, int]] = field(default_factory=dict)
    # Pictures missing a demanded fact after its producer answered, or whose stored
    # evidence is damaged, with the reason, one entry each. They leave the film like an
    # unservable source instead of failing the whole run.
    dropped_sources: Mapping[str, str] = field(default_factory=dict)
    # Clips whose `detector_frames:` failure is the clip's own (a 404, a damaged file).
    unreadable_clips: tuple[str, ...] = ()

    @property
    def complete(self) -> bool:
        """Whether the cut has what it was promised.

        A clip whose frames could not be sampled is not part of that: the exposure head
        read its preview instead, which is what every source was read on before there were
        frames, and the failure is named rather than blocking the cut. Nor is an attached
        clip Immich would not serve, which leaves its still in the film either way.
        Motion descriptions are optional: absent lines leave the pick its plain clip facts.
        """
        return not any(not key.startswith("motion:") for key in self.missing_by_producer) and all(
            key in ("motion", "obstruction")
            or key.startswith(
                (
                    "motion:",
                    "detector_frames:",
                    f"{CLIP_COMPANION}:",
                    CLIP_FRAMES_HEAD,
                    VIDEO_MOTION,
                    "obstruction:",
                    "obstruction_frames",
                )
            )
            for key in self.failures
        )

    @property
    def producer_failures(self) -> tuple[str, ...]:
        """Failures that name a producer rather than one picture.

        The per-asset entries are keyed by asset id and there can be thousands
        of them; these are the ones worth putting in a message, because they say
        why a whole producer contributed nothing.
        """
        return tuple(
            reason
            for key, reason in sorted(self.failures.items())
            if not key.startswith(
                (
                    "preview:",
                    "pixel:",
                    "caption:",
                    "motion:",
                    "detector_frames:",
                    CLIP_COMPANION,
                    f"{CLIP_FRAMES_HEAD}:",
                    f"{VIDEO_MOTION}:",
                    "obstruction",
                    "obstruction_frames",
                )
            )
        )

    def stage_rates(self) -> dict[str, float]:
        """Seconds per picture for each stage that ran, rounded to the millisecond.

        A wall-clock total cannot tell a deployment which producer it cannot afford.
        These are the numbers the tier decision turns on, taken on the machine that
        will run it rather than on the machine the table was written on.
        """
        return _per_picture(self.seconds_by_stage, self.pictures_by_stage)

    def service_rates(self) -> dict[str, float]:
        """Seconds per picture the service itself reported, for the stages that ran there."""
        return _per_picture(self.service_seconds_by_stage, self.pictures_by_stage)


def _per_picture(seconds: Mapping[str, float], pictures: Mapping[str, int]) -> dict[str, float]:
    return {
        stage: round(seconds[stage] / count, 4)
        for stage, count in pictures.items()
        if count and stage in seconds
    }


@dataclass(frozen=True)
class PreparationPorts:
    """Stage seams for offline tests and embedders; defaults are real package producers."""

    captions: Callable = prepare_captions
    heads: Callable = prepare_heads
    detectors: Callable = prepare_detectors
    motion: Callable = prepare_motion_lines
    clip_frames: Callable = prepare_clip_frames
    video_motion: Callable = bank_video_motion


# Pictures per write while a producer banks as it goes: a crash costs at most this many.
BANK_BATCH = 256


def _noop_progress(_stage: str, _done: int, _total: int) -> None:
    pass


def _naming_somebody(source: Sequence[Asset]) -> tuple[str, ...]:
    return tuple(a.id for a in source if any(p.name.strip() for p in a.people))


def _noop_asset(_asset_id: str) -> None:
    pass


@dataclass(frozen=True)
class _Acquisition:
    """The seams, callbacks and accumulated failures every producer stage shares."""

    providers: PreparationPorts
    preparation_config: EditorialPreparationConfig
    triage_config: TriageConfig
    inference_config: InferenceConfig
    store: Store
    preview_for: Callable[[str], bytes]
    check: Callable[[], None]
    report: Callable[[str, int, int], None]
    # Named separately from `report` because a count is not a picture: only the
    # per-asset loops here know which one they just finished, and the producers
    # `report` is also handed work in batches they cannot name.
    note: Callable[[str], None]
    failures: dict[str, str]
    llm_config: LLMConfig | None = None
    # Told how many bytes each preview written to the cache added, so the cache's
    # budget check can run off its own running total instead of walking the tree.
    wrote: Callable[[int], None] = lambda _bytes: None
    # Sources the server refused by name, kept apart from `failures` so the
    # completeness check never reads them as a producer that went down.
    unservable: dict[str, str] = field(default_factory=dict)
    # Pictures a producer answered for but left without a demanded fact, or whose own
    # stored evidence is damaged: they leave the film, named, and the run goes on without
    # them (a bad picture drops, never the film). A producer that could not be reached
    # stays in `failures` and still stops the run.
    dropped: dict[str, str] = field(default_factory=dict)
    unreadable_clips: set[str] = field(default_factory=set)
    # The run's own sources. An attached clip read on the side is not one: when it cannot
    # be read, its still stays in the film and the clip is a named, non-blocking failure.
    sources: frozenset[str] = frozenset()
    # Seconds and pictures per stage, so one real run over a real library yields the
    # per-producer numbers a wall-clock total cannot: the tier decision turns on them.
    seconds: dict[str, float] = field(default_factory=dict)
    pictures: dict[str, int] = field(default_factory=dict)
    service_seconds: dict[str, float] = field(default_factory=dict)
    transfer: dict[str, dict[str, int]] = field(default_factory=dict)
    # How many preview and face reads may be in flight at once; 1 reads one at a time.
    read_workers: int = 1
    # Where selection reads scene prints; the heads pass banks each pack it decides there.
    scene_prints: Path | None = None

    def scoped(self, scope: str) -> _Acquisition:
        """Keep video and attached-clip work distinct without changing their fact producers."""
        return replace(
            self, report=lambda stage, done, total: self.report(f"{scope}.{stage}", done, total)
        )

    def drop(self, asset_id: str, reason: str) -> None:
        """One picture leaves the film with its reason; the producer itself answered."""
        if asset_id in self.sources:
            self.dropped.setdefault(asset_id, reason)
        else:
            self.failures[f"{CLIP_COMPANION}:{asset_id}"] = reason

    def transfers(self) -> dict[str, dict[str, int]]:
        return {stage: counts.copy() for stage, counts in self.transfer.items()}

    def result(self, before, after, preview_missing, *, requested, caption_provenance):
        produced = {key: len(values) - len(after.get(key, ())) for key, values in before.items()}
        # A server-refused source is an exclusion, not a gap in each dependent producer.
        excluded = self.unservable | self.dropped
        after = _without(after, excluded)
        if still_missing := [a for a in preview_missing if a not in excluded]:
            after["preview"] = tuple(still_missing)
        demanded = _demanded_producers(self.preparation_config)
        if collected := timing.active():
            collected.diagnostics["cache"] = "cold" if any(produced.values()) else "warm"
            collected.diagnostics["missing_capabilities"] = list(self.failures)
            collected.diagnostics["dropped_sources"] = len(self.dropped)
            collected.diagnostics["dropped_reasons"] = _reason_counts(self.dropped)
        if self.dropped:
            logger.warning(
                "%d pictures left out: %s",
                len(self.dropped),
                "; ".join(f"{reason} ({n})" for reason, n in _reason_counts(self.dropped).items()),
            )
        return PreparationResult(
            requested,
            {key: value for key, value in after.items() if demanded(key)},
            self.failures,
            {key: value for key, value in produced.items() if demanded(key)},
            self.preparation_config.tier,
            self.seconds.copy(),
            self.pictures.copy(),
            self.service_seconds.copy(),
            caption_provenance=caption_provenance,
            unservable_sources=dict(sorted(self.unservable.items())),
            transfer_by_stage=self.transfers(),
            dropped_sources=dict(sorted(self.dropped.items())),
            unreadable_clips=tuple(sorted(self.unreadable_clips)),
        )

    @contextmanager
    def timed(self, stage: str, pictures: int) -> Iterator[None]:
        # These producers announce their own entry, including whole-pass frame offsets.
        if stage not in {"detector_frames", "remote_frames"}:
            self.report(stage, 0, pictures)
        with timing.span(f"preparation.{stage}", items=pictures) as measured:
            try:
                yield
            finally:
                self.pictures[stage] = self.pictures.get(stage, 0) + pictures
        self.seconds[stage] = self.seconds.get(stage, 0.0) + measured.duration

    def previews(
        self,
        ids: Sequence[str],
        cache_path: Path,
        fetch_preview,
        edited_by_id: Mapping[str, bool] | None = None,
    ) -> tuple[dict[str, Path], list[str]]:
        paths: dict[str, Path] = {}
        unusable: list[str] = []

        def path_of(asset_id: str) -> Path:
            subdir = asset_id[:2] if len(asset_id) >= 2 else "00"
            return cache_path / subdir / f"{asset_id}_preview.jpg"

        def fetch(asset_id: str) -> int:
            edited = (edited_by_id or {}).get(asset_id, False)  # #2114: may be stale
            return ensure_preview(path_of(asset_id), asset_id, fetch_preview, edited=edited)

        with self.timed("previews", len(ids)):
            answers = read_each(ids, fetch, workers=self.read_workers, check=self.check)
            for index, (asset_id, written, exc) in enumerate(answers, 1):
                if exc is None:
                    self.wrote(written or 0)
                    paths[asset_id] = path_of(asset_id)
                    self.note(asset_id)
                elif isinstance(exc, AccountReadFailed):
                    raise exc
                else:
                    unusable.append(asset_id)
                    if preview_refused(exc):
                        self.unservable[asset_id] = PREVIEW_UNAVAILABLE
                    elif isinstance(exc, PreviewUnusable):
                        self.drop(asset_id, str(exc))
                    else:
                        self.failures[f"preview:{asset_id}"] = f"{type(exc).__name__}: {exc}"
                self.report("previews", index, len(ids))
        return paths, unusable

    def pixels(self, asset_ids: Sequence[str]) -> None:
        measured: list[dict[str, Any]] = []
        rows = measured_rows(
            asset_ids, self.preview_for, check=self.check, workers=min(4, available_cpus() - 1)
        )
        with self.timed("pixels", len(asset_ids)):
            try:
                for index, (asset_id, row) in enumerate(rows, 1):
                    if isinstance(row, _UNREADABLE_PICTURE):
                        self.drop(
                            asset_id,
                            f"pixel facts could not be measured from its preview "
                            f"({type(row).__name__})",
                        )
                    elif isinstance(row, Exception):
                        self.failures[f"pixel:{asset_id}"] = f"{type(row).__name__}: {row}"
                    else:
                        measured.append(row)
                        self.note(asset_id)
                    if len(measured) >= BANK_BATCH:
                        remember_pixels(self.store, measured)
                        measured.clear()
                    self.report("pixels", index, len(asset_ids))
            finally:
                # A stop keeps what was measured, as a per-picture commit kept it.
                remember_pixels(self.store, measured)
        refresh_threshold(self.store)

    def faces(
        self, source: Sequence[Asset], fetch_faces, *, flipped_edits: frozenset[str] = frozenset()
    ) -> None:
        """Bank where each face sits in the pictures that name somebody.

        Only those pictures: a frame naming nobody has no subject to be framed well
        or badly, so its geometry answers no question the cut asks. Without a reader
        for them nothing is banked and every line stays what it was.
        """
        if fetch_faces is None:
            return
        named = _naming_somebody(source)
        asset_ids = ids_owing_faces(faces_unread(self.store, named), named, flipped_edits)
        read: dict[str, Sequence[FaceBox]] = {}
        with self.timed("faces", len(asset_ids)):
            try:
                answers = read_each(
                    asset_ids, fetch_faces, workers=self.read_workers, check=self.check
                )
                for index, (asset_id, boxes, exc) in enumerate(answers, 1):
                    if exc is None:
                        read[asset_id] = cast(Sequence[FaceBox], boxes)
                    elif isinstance(exc, AccountReadFailed):
                        raise exc
                    else:
                        self.failures[f"faces:{asset_id}"] = f"{type(exc).__name__}: {exc}"
                    if len(read) >= BANK_BATCH:
                        remember_faces(self.store, read)
                        read.clear()
                    self.report("faces", index, len(asset_ids))
            finally:
                remember_faces(self.store, read)

    def public_heads(
        self,
        asset_ids: Sequence[str],
        head_versions: Mapping[str, str],
        obstruction_ids: Sequence[str] = (),
    ) -> None:
        """One encoder pass: the public heads, and the rank-only obstruction head (#2022)
        that `complete` never waits on."""
        self.check()
        try:
            with self.timed("public_heads", len({*asset_ids, *obstruction_ids})):
                failures = self.providers.heads(
                    asset_ids=asset_ids,
                    store=self.store,
                    bundle_path=self.preparation_config.head_bundle_path,
                    encoder_path=self.triage_config.encoder_path,
                    head_versions=head_versions,
                    preview_for=self.preview_for,
                    batch_size=self.preparation_config.batch_size,
                    check_cancelled=self.check,
                    progress=self.report,
                    provider=self.triage_config.provider,
                    obstruction_ids=obstruction_ids,
                    obstruction_bundle_path=self.preparation_config.obstruction_bundle_path,
                    scene_prints=self.scene_prints,
                )
            for key, reason in (failures or {}).items():
                head, _, asset_id = key.partition(":")
                if head == PUBLIC_STAGE and asset_id:
                    # The encoder ran and could not read this one preview.
                    self.drop(
                        asset_id,
                        f"no head row: the public heads could not read its preview "
                        f"({reason.partition(':')[0]})",
                    )
                else:
                    self.failures[key] = reason
        except AccountReadFailed:
            raise
        except Exception as exc:
            # A pass only the rank-only head asked for fails as that head, never the cut.
            self.failures["public_heads" if asset_ids else "obstruction"] = (
                f"{type(exc).__name__}: {exc}"
            )

    def remote_facts(self, pending: Mapping[str, Mapping[str, str]]) -> bool:
        """Bank the offloaded producers from the service; False when it did not answer.

        A failure is never silent: it is recorded against the endpoint in the
        preparation report, which both surfaces print, and says whether the local
        producers took over. Whatever the service banked before failing stays
        banked; the local path re-derives only what is still missing.
        """
        if not pending:
            return True
        self.check()
        try:
            with self.timed("remote_facts", len(pending)):
                charged = prepare_remote_facts(
                    pending=pending,
                    store=self.store,
                    config=self.inference_config,
                    preview_for=self.preview_for,
                    check_cancelled=self.check,
                    progress=self.report,
                    on_asset=self.note,
                )
            if charged is not None:
                self.service_seconds["remote_facts"] = (
                    self.service_seconds.get("remote_facts", 0.0) + charged
                )
            return True
        except RemoteFactsError as exc:
            endpoint = self.inference_config.facts_base_url
            outcome = (
                "the local producers took over"
                if self.inference_config.fallback_to_local
                else "no local fallback (inference.fallback_to_local is off)"
            )
            self.failures["remote_facts"] = f"inference service at {endpoint}: {exc}; {outcome}"
            return False

    def detectors(
        self,
        pending: Mapping[str, Sequence[str]],
        preview_paths: Mapping[str, Path],
        frame_paths: Mapping[str, Sequence[Path]],
    ) -> None:
        self.check()
        demanded = sum(len(ids) for ids in pending.values())
        try:
            with self.timed("detectors", demanded):
                errors = self.providers.detectors(
                    pending=pending,
                    store=self.store,
                    preview_paths=preview_paths,
                    frame_paths=frame_paths,
                    python=self.preparation_config.detector_python,
                    cache_dir=self.preparation_config.detector_cache_dir,
                    marqo_onnx=self.preparation_config.marqo_onnx_path,
                    allow_downloads=self.preparation_config.allow_model_downloads,
                    batch_size=self.preparation_config.batch_size,
                    check_cancelled=self.check,
                    progress=self.report,
                )
            for key, value in errors.items():
                head, _, asset_id = key.rpartition(":")
                if asset_id in pending.get(head, ()):
                    # The detector ran and could not open this source's preview or frames.
                    self.drop(asset_id, f"no {head} row: its detector could not read it")
                else:
                    self.failures[f"detector:{key}"] = value
        except AccountReadFailed:
            raise
        except Exception as exc:
            self.failures["detectors"] = f"{type(exc).__name__}: {exc}"

    def clip_frames(
        self,
        frame_paths: Mapping[str, Sequence[Path]],
        obstruction: Mapping[str, Sequence[Path]] | None = None,
        videos: Mapping[str, Asset] | None = None,
    ) -> None:
        """Read each clip's sampled frames once: the frame head for the clips that owe it,
        the obstruction head (#2022) for the videos in ``obstruction``. A clip it cannot
        read, or a producer that cannot run, leaves the clip on its preview's reading and
        never the cut."""
        self.check()
        obstruction = obstruction or {}
        try:
            with self.timed(CLIP_FRAMES_HEAD, len({*frame_paths, *obstruction})):
                errors = self.providers.clip_frames(
                    frame_paths=frame_paths,
                    store=self.store,
                    bundle_path=self.preparation_config.head_bundle_path,
                    encoder_path=self.triage_config.encoder_path,
                    check_cancelled=self.check,
                    provider=self.triage_config.provider,
                    progress=self.report,
                    obstruction=obstruction,
                    videos=videos or {},
                    obstruction_bundle_path=self.preparation_config.obstruction_bundle_path,
                )
            self.failures.update(errors)
        except AccountReadFailed:
            raise
        except Exception as exc:
            self.failures[CLIP_FRAMES_HEAD] = f"{type(exc).__name__}: {exc}"

    def video_motion(
        self, frame_paths: Mapping[str, Sequence[Path]], videos: Mapping[str, Asset]
    ) -> None:
        """Bank each video's residual over the frames already sampled for it; a video it
        cannot measure stays unmeasured, as every video was, and never blocks the cut."""
        self.check()
        try:
            with self.timed(VIDEO_MOTION, len(frame_paths)):
                errors = self.providers.video_motion(
                    store=self.store, videos=videos, frame_paths=frame_paths, progress=self.report
                )
            self.failures.update({f"{VIDEO_MOTION}:{k}": v for k, v in errors.items()})
        except AccountReadFailed:
            raise
        except Exception as exc:
            self.failures[VIDEO_MOTION] = f"{type(exc).__name__}: {exc}"

    def captions(self, asset_ids: Sequence[str]) -> None:
        self.check()
        try:
            options = {}
            if self.preparation_config.caption_provider == "llm":
                if self.llm_config is None:
                    raise ValueError("LLM captioning needs the configured LLM")
                options = {"llm_config": self.llm_config}
            with self.timed("captions", len(asset_ids)):
                errors = self.providers.captions(
                    store=self.store,
                    asset_ids=tuple(asset_ids),
                    preview_for=self.preview_for,
                    base_url=self.preparation_config.caption_base_url,
                    api_key=self.preparation_config.caption_api_key,
                    artifact_id=self.preparation_config.caption_artifact_id,
                    timeout=self.preparation_config.caption_timeout_seconds,
                    concurrency=self.preparation_config.caption_concurrency,
                    check_cancelled=self.check,
                    progress=self.report,
                    **options,
                )
            self.failures.update({f"caption:{key}": value for key, value in errors.items()})
        except (PermissionError, CaptionServerBusy) as exc:
            # The endpoint answered (it wants a credential, or its GPU is busy with another
            # phase); repointing the URL is not the fix.
            self.failures["captions"] = str(exc)
        except AccountReadFailed:
            raise
        except Exception as exc:
            hint = (
                "check the configured LLM's image and structured-output support"
                if self.preparation_config.caption_provider == "llm"
                else "configure caption_base_url with the compact-v3 public model endpoint"
            )
            self.failures["captions"] = f"{type(exc).__name__}: {exc}; {hint}"

    def motion(
        self,
        store: Store,
        sources: Sequence[MotionSource],
        read_playback: Callable[[str, int, int], tuple[bytes, int]],
    ) -> None:
        self.check()
        config = self.preparation_config
        try:
            llm = None
            options = {}
            if config.caption_provider == "llm":
                if self.llm_config is None:
                    raise ValueError("LLM captioning needs the configured LLM")
                llm = resolved_llm_config(self.llm_config)
                options = {
                    "producer": motion_producer(
                        llm_caption_identity(llm, config.caption_artifact_id)
                    ),
                    "caption_origin": asdict(
                        CaptionOrigin(
                            model_id=llm.model,
                            endpoint=llm.base_url,
                            artifact_id=config.caption_artifact_id,
                        )
                    ),
                }
            with self.timed("motion", len(sources)):
                outcome = self.providers.motion(
                    store=store,
                    sources=tuple(sources),
                    sample=playback_sampler(read_playback),
                    ask=seat_asker(
                        config.caption_base_url,
                        api_key=config.caption_api_key,
                        timeout=config.caption_timeout_seconds,
                        llm_config=llm,
                    ),
                    concurrency=config.caption_concurrency,
                    check_cancelled=self.check,
                    progress=self.report,
                    **options,
                )
        except PermissionError as exc:
            self.failures["motion"] = str(exc)
            return
        except AccountReadFailed:
            raise
        except Exception as exc:
            self.failures["motion"] = f"{type(exc).__name__}: {exc}"
            return
        self.failures.update({f"motion:{key}": value for key, value in outcome.failures.items()})
        self.transfer["motion"] = {
            "bytes": outcome.bytes_read,
            "requests": outcome.requests,
            "seat_calls": outcome.seat_calls,
        }


def _report_reused_work(stage, before, ids, preparation_config) -> None:
    demanded = _demanded_producers(preparation_config)
    owing = {asset_id for key, values in before.items() if demanded(key) for asset_id in values}
    reused = len(set(ids) - owing)
    if reused:
        stage.report("reused", reused, len(ids))
    if not preparation_config.demands_models:
        stage.report("skipped_models", 0, 0)
    if not preparation_config.demands_captions:
        stage.report("skipped_captions", 0, 0)


def prepare_editorial_annotations(
    *,
    assets: Sequence[Asset],
    store: Store,
    thumbnail_cache,
    preparation_config: EditorialPreparationConfig,
    triage_config: TriageConfig,
    head_versions: Mapping[str, str],
    inference_config: InferenceConfig | None = None,
    llm_config: LLMConfig | None = None,
    description_model: str = DESCRIPTION_MODEL,
    pixel_producer_key: str = PRODUCER_KEY,
    fetch_preview: Callable[[str], bytes | None] | None = None,
    fetch_faces: Callable[[str], Sequence[FaceBox]] | None = None,
    progress: Callable[[str, int, int], None] | None = None,
    on_asset: Callable[[str], None] | None = None,
    check_cancelled: Callable[[], None] | None = None,
    ports: PreparationPorts | None = None,
    read_playback: Callable[[str, int, int], tuple[bytes, int]] | None = None,
    inspect_clips: bool = True,
    acquire_motion: bool = True,
    read_workers: int = 1,
    scene_prints: Path | None = None,
) -> PreparationResult:
    """Prepare the supplied source scope, reusing facts under their exact producer identity.

    ``fetch_preview`` receives an asset ID and returns the Immich preview bytes.
    It is called once for an absent or corrupt preview. A caller may provide
    ThumbnailCache or its directory; successful fetches use the same native disk
    layout. ``on_asset`` is told the ID of each picture this pass finishes, so a
    surface watching a long stage can show them; it is never told about one
    whose preview could not be read. ``read_playback`` answers a byte range of a video's
    playback rendition with its full size; without it no motion line is produced.
    ``inspect_clips=False`` defers playback and video exposure until candidate inspection.
    Cuts set ``acquire_motion=False``: their rules draft/refinement does not consume
    motion sentences, so this pass neither acquires nor reports them as missing.
    Explicit prepare retains motion acquisition and its completeness report.
    ``read_workers`` bounds how many preview and face reads are in flight at once; above 1,
    ``fetch_preview`` and ``fetch_faces`` must be safe to call from several threads.
    ``scene_prints`` is the bank selection reads scene prints from; the heads pass fills it.
    """
    cache_path = Path(getattr(thumbnail_cache, "cache_dir", thumbnail_cache))
    source = tuple({asset.id: asset for asset in assets}.values())
    if not inspect_clips:
        read_playback = None
    ids = tuple(asset.id for asset in source)
    stage = _Acquisition(
        providers=ports or PreparationPorts(),
        preparation_config=preparation_config,
        triage_config=triage_config,
        inference_config=inference_config or InferenceConfig(),
        llm_config=llm_config,
        store=store,
        preview_for=lambda asset_id: cached_preview(cache_path, asset_id),
        check=check_cancelled or current_check_cancelled,
        report=progress or _noop_progress,
        note=on_asset or _noop_asset,
        failures={},
        wrote=getattr(thumbnail_cache, "note_written", None) or (lambda _bytes: None),
        read_workers=read_workers,
        scene_prints=scene_prints,
        sources=frozenset(ids),
    )
    stage.check()
    flipped_edits = edited_mismatch_ids(store, source)  # before `remember_assets` overwrites it
    forget_edited_facts(store, flipped_edits)
    edited_by_id = edited_preview_targets(source, flipped_edits)
    preview_paths, preview_missing = stage.previews(ids, cache_path, fetch_preview, edited_by_id)
    # This stage writes into the cache layout directly rather than through `put`,
    # so the periodic check `put` performs never sees the previews a scope brings
    # in -- and on a rerun, where nothing is fetched, nothing checks at all. The
    # cap belongs to the directory, not to whoever last wrote to it. The cache keeps a
    # running total (`wrote` above feeds it), so this is free until the run goes over.
    enforce_budget = getattr(thumbnail_cache, "enforce_budget", None)
    if callable(enforce_budget):
        enforce_budget()

    def outstanding() -> tuple[dict[str, tuple[str, ...]], tuple[str, ...]]:
        missing, unavailable = missing_facts(
            store,
            ids,
            description_model=description_model,
            head_versions=head_versions,
            pixel_producer_key=pixel_producer_key,
            preview_for=stage.preview_for,
        )
        return (missing if inspect_clips else deferred_exposure(missing, source)), unavailable

    remember_assets(store, source)
    _ensure_sharpness_threshold(store, pixel_producer_key)
    carry_still_exposure(store, source, head_versions)
    before, _ = outstanding()
    before = owing_flipped_edits(
        before, flipped_edits, pixel_producer_key, description_model, head_versions
    )
    _report_reused_work(stage, before, ids, preparation_config)
    available = set(preview_paths)

    def pending(key: str) -> tuple[str, ...]:
        return tuple(asset_id for asset_id in before.get(key, ()) if asset_id in available)

    _acquire_pixels(stage, pending(f"pixel:{pixel_producer_key}"), pixel_producer_key)
    stage.faces(source, fetch_faces, flipped_edits=flipped_edits)
    if preparation_config.demands_models:
        # The process's own scratch, which the next start sweeps if this run is killed
        # mid-batch; frames written straight into the cache outlived their run. The cache
        # stays the fallback outside a CLI or server process, where system temp may be full.
        frames = DetectorFrames(source, read_playback, active_scratch() or cache_path)
        clips = heads_missing_for(
            store, sorted(frames.video_ids), CLIP_FRAMES_HEAD, CLIP_FRAMES_VERSION
        )
        motion_owed = videos_owing_motion(store, source, frames.video_ids)
        acquire_model_facts(
            stage,
            before,
            ids,
            available,
            pending,
            head_versions,
            preview_paths,
            frames,
            clips,
            motion_owed,
        )
        acquire_clip_companions(stage, frames, cache_path, fetch_preview, head_versions)
    if preparation_config.demands_captions:
        _acquire_captions(stage, pending(f"description:{description_model}"), description_model)
    motion = MotionScope(
        source,
        store,
        read_playback,
        # Film refinement does not consume motion sentences. A producer not requested
        # by this pass is not missing evidence, even on a cold annotation store.
        demanded=preparation_config.demands_captions and acquire_motion,
        producer=motion_producer(description_model),
    )
    if acquire_motion:
        motion.acquire(stage.motion, store, before)
    stage.check()
    after, undescribable = outstanding()
    if undescribable:
        logger.info(
            "The caption model could not describe %d picture(s); they are used without a caption",
            len(undescribable),
        )
    motion.report(store, after)
    return stage.result(
        before,
        after,
        preview_missing,
        requested=len(ids),
        caption_provenance=origins_for(store, ids, description_model)
        if preparation_config.demands_captions
        else {},
    )


def _reason_counts(dropped: Mapping[str, str]) -> dict[str, int]:
    """How many pictures left for each reason, largest first."""
    counts = Counter(dropped.values())
    return dict(sorted(counts.items(), key=lambda item: (-item[1], item[0])))


def _without(
    missing: Mapping[str, tuple[str, ...]], excluded: Mapping[str, str]
) -> dict[str, tuple[str, ...]]:
    if not excluded:
        return dict(missing)
    remaining = {key: tuple(a for a in ids if a not in excluded) for key, ids in missing.items()}
    return {key: ids for key, ids in remaining.items() if ids}


def _demanded_producers(
    preparation_config: EditorialPreparationConfig,
) -> Callable[[str], bool]:
    """Whether a producer key was asked for at all, so an absence can be named or ignored."""

    def demanded(key: str) -> bool:
        if key.startswith(("description:", "motion:")):
            return preparation_config.demands_captions
        if key.startswith("head:"):
            return preparation_config.demands_models
        return True

    return demanded


def _ensure_sharpness_threshold(store: Store, pixel_producer_key: str) -> None:
    if pixel_producer_key != PRODUCER_KEY:
        return
    t = pixel_facts_thresholds
    with store.connect() as connection:
        banked = connection.execute(
            sa.select(t.c.name).where(t.c.name == "sharpness_p10", t.c.producer_key == PRODUCER_KEY)
        ).first()
    if not banked:
        refresh_threshold(store)


def _acquire_pixels(
    stage: _Acquisition,
    asset_ids: Sequence[str],
    pixel_producer_key: str,
) -> None:
    if not asset_ids:
        return
    if pixel_producer_key != PRODUCER_KEY:
        stage.failures["pixel_provider"] = (
            f"no packaged producer for {pixel_producer_key}; accepted producer is {PRODUCER_KEY}"
        )
        return
    stage.pixels(asset_ids)


def _acquire_captions(
    stage: _Acquisition,
    asset_ids: Sequence[str],
    description_model: str,
) -> None:
    if not asset_ids:
        # A scope already captioned still shows the producer in the cost table, so a pass
        # that owed nothing never reads as one that never captioned (#2150).
        with stage.timed("captions", 0):
            return
    accepted = DESCRIPTION_MODEL
    if stage.preparation_config.caption_provider == "llm" and stage.llm_config is not None:
        accepted = llm_caption_identity(
            stage.llm_config, stage.preparation_config.caption_artifact_id
        )
    if description_model != accepted:
        stage.failures["caption_provider"] = (
            f"no packaged producer for {description_model}; accepted producer is {accepted}"
        )
        return
    # Do not pay for captions that would collide with malformed immutable rows. Such a
    # picture is left out, named; the rest of the window still prepares (#3177).
    claims = caption_claims(
        stage.store, asset_ids, description_model, preview_for=stage.preview_for
    )
    clean_ids = []
    for asset_id in asset_ids:
        if asset_id in claims.undescribable:
            # The model's verdict on this preview: no caption, and the picture stays (#3221).
            continue
        if asset_id in claims.conflicting:
            stage.dropped[asset_id] = (
                "invalid or conflicting existing compact caption evidence; store repair is required"
            )
        else:
            clean_ids.append(asset_id)
    if clean_ids:
        stage.captions(clean_ids)
