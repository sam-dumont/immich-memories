"""Read canonical episodes from annotation text, filling only cold identities."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from hashlib import sha256
from typing import Protocol, TypeVar

from immich_memories.analysis.corpus.groups import EditorialGroupProjection
from immich_memories.analysis.corpus.records import (
    DecisionProvenance,
    EditorialCandidate,
    RequestTrace,
)
from immich_memories.analysis.judgments.strict_json import bounded_model_text
from immich_memories.analysis.reading.annotation_lines import AnnotationLineBatch
from immich_memories.analysis.reading.cull_answer import CullDecision
from immich_memories.analysis.reading.demand import unread_line
from immich_memories.analysis.reading.episode_answers import (
    WHAT_HAPPENED_MAX_CHARS,
    WHAT_HAPPENED_REFUSED_BEFORE_QUOTES,
    EpisodePageReading,
    EpisodeRequestScope,
    EpisodeResponseDiagnostic,
    TextEpisodeReadDiagnostics,
    read_response_result,
)
from immich_memories.analysis.reading.episode_paging import (
    TextEpisodeRequestLimits,
    episode_completion_budget,
    episode_page_scopes,
    pack_episode_scopes,
)
from immich_memories.analysis.reading.episode_prompt import (
    AlbumNames,
    EpisodePromptFacts,
    episode_prompt,
    episode_retry_prompt,
)
from immich_memories.analysis.reading.evidence_provenance import EpisodeEvidenceLines
from immich_memories.analysis.reading.prose_shapes import episode_reading_shape
from immich_memories.operations.cut_progress import StageUpdate, announce_stage
from immich_memories.progress_text import Stage
from immich_memories.store.episode_readings import (
    BankedEpisodeReading,
    EpisodeCullDecision,
    EpisodeReadingIdentity,
    EpisodeReadingProducer,
    EpisodeReadingStore,
    EpisodeRefusal,
    EpisodeRepresentative,
)

logger = logging.getLogger(__name__)

_PROVIDER_FAILED = "text episode provider failed"
_UNUSABLE = "text episode response was missing or invalid; full membership retained"
# What a refusal keeps of the answer it was filed over: enough to see its shape.
_EXCERPT_CHARS = 1_200


class AnnotationLineReader(Protocol):
    """Build the one complete prompt line for every requested asset."""

    def lines_for(self, asset_ids: tuple[str, ...]) -> AnnotationLineBatch: ...


@dataclass(frozen=True, slots=True)
class EpisodeCacheRequestPlan:
    """The exact cache partition and initial request shape before any model call."""

    requested_identities: tuple[EpisodeReadingIdentity, ...]
    cache_hit_identities: tuple[EpisodeReadingIdentity, ...]
    missing_identities: tuple[EpisodeReadingIdentity, ...]
    initial_page_count: int
    initial_pack_count: int
    oversized_page_count: int
    # Asked before and refused: neither answered nor owed, and never asked again under this key.
    refused_identities: tuple[EpisodeReadingIdentity, ...] = ()

    def __post_init__(self) -> None:
        requested = frozenset(self.requested_identities)
        parts = (
            frozenset(self.cache_hit_identities),
            frozenset(self.missing_identities),
            frozenset(self.refused_identities),
        )
        sizes = (
            len(self.cache_hit_identities),
            len(self.missing_identities),
            len(self.refused_identities),
        )
        if len(requested) != len(self.requested_identities):
            raise ValueError("episode request plan identities must be unique")
        if (
            [len(part) for part in parts] != list(sizes)
            or sum(sizes) != len(requested)
            or frozenset.union(*parts) != requested
        ):
            raise ValueError("episode request plan must exactly partition cache hits and misses")
        if (
            min(
                self.initial_page_count,
                self.initial_pack_count,
                self.oversized_page_count,
            )
            < 0
        ):
            raise ValueError("episode request plan counts cannot be negative")
        if self.initial_pack_count + self.oversized_page_count > self.initial_page_count:
            raise ValueError("episode request plan packs cannot exceed its pages")


EpisodeRequestPlanGuard = Callable[[EpisodeCacheRequestPlan], None]
EpisodeEvidenceRecorder = Callable[[Sequence[EpisodeEvidenceLines]], None]


@dataclass(frozen=True)
class EpisodeEditorialEvidence:
    """One demanded canonical episode and the semantic reading outcome."""

    projection: EditorialGroupProjection
    identity: EpisodeReadingIdentity | None
    reading: BankedEpisodeReading | None
    cache_hit: bool
    unavailable_reason: str | None
    # Unread because an earlier run's refusal of this exact question was remembered, not
    # because this run asked and failed (#2682).
    remembered_refusal: bool = False

    def __post_init__(self) -> None:
        if (self.reading is None) == (self.unavailable_reason is None):
            raise ValueError("episode evidence needs exactly one reading outcome")
        if self.reading is not None and (
            self.identity is None
            or self.reading.identity != self.identity
            or self.reading.full_asset_ids != self.projection.group.candidate_ids
        ):
            raise ValueError("episode evidence must preserve canonical identity and membership")
        if self.cache_hit and self.reading is None:
            raise ValueError("an unavailable episode cannot be a cache hit")
        if self.remembered_refusal and self.reading is not None:
            raise ValueError("a read episode cannot be a remembered refusal")


@dataclass(frozen=True)
class TextEpisodeReadResult:
    """Demanded episode evidence plus visible fail-open diagnostics."""

    episodes: tuple[EpisodeEditorialEvidence, ...]
    annotation_batch: AnnotationLineBatch
    warnings: tuple[str, ...]
    actual_calls: int
    request_trace: RequestTrace | None = None
    diagnostics: TextEpisodeReadDiagnostics = TextEpisodeReadDiagnostics()

    def __post_init__(self) -> None:
        if self.actual_calls < 0:
            raise ValueError("episode reading call count cannot be negative")
        if self.request_trace is not None and self.request_trace.actual_calls != self.actual_calls:
            raise ValueError("episode request trace must carry the exact call count")

    @property
    def cull_decisions(self) -> tuple[CullDecision, ...]:
        """Return typed decisions from every successfully read episode."""
        return tuple(
            CullDecision(decision.asset_id, decision.bucket)
            for episode in self.episodes
            if episode.reading is not None
            for decision in episode.reading.cull_decisions
        )

    @property
    def judged_asset_ids(self) -> tuple[str, ...]:
        """Every picture a successful reading looked at, rejected or kept.

        The rejects alone cannot say which pictures were judged: an episode
        that failed to read also rejects nothing.
        """
        return tuple(
            dict.fromkeys(
                asset_id
                for episode in self.episodes
                if episode.reading is not None
                for asset_id in episode.reading.full_asset_ids
            )
        )

    def representative_for(
        self,
        candidates: tuple[EditorialCandidate, ...],
    ) -> tuple[str, str]:
        """Choose the first surviving banked representative, then a safe rule fallback."""
        if not candidates:
            raise ValueError("cannot represent an empty moment")
        candidate_ids = {candidate.asset_id for candidate in candidates}
        for episode in self.episodes:
            if episode.reading is None:
                continue
            for representative in episode.reading.representatives:
                if representative.asset_id in candidate_ids:
                    return representative.asset_id, representative.reason
        favourite = next((candidate for candidate in candidates if candidate.favourite), None)
        if favourite is not None:
            return favourite.asset_id, "rule fallback: protected favourite"
        return candidates[0].asset_id, "rule fallback: first surviving frame"


class CachedTextEpisodeReader:
    """Resolve demanded full episodes from the bank before asking a text model."""

    def __init__(
        self,
        *,
        store: EpisodeReadingStore,
        producer: EpisodeReadingProducer,
        annotations: AnnotationLineReader,
        requester: Callable[[str], str],
        limits: TextEpisodeRequestLimits | None = None,
        request_plan_guard: EpisodeRequestPlanGuard | None = None,
        strict_persistence_readback: bool = False,
        record_evidence: EpisodeEvidenceRecorder | None = None,
        albums: AlbumNames | None = None,
        lean: bool = False,
        served_by: EpisodeReadingProducer | None = None,
    ) -> None:
        """`lean` asks the film's on-demand question (no Cull, one representative); a reading
        banked under `served_by`, a question that asks for more, answers it for free."""
        self._lean = lean
        self._served_by = served_by
        self._store = store
        self._producer = producer
        self._annotations = annotations
        self._requester = requester
        self._albums = albums
        self._limits = limits or TextEpisodeRequestLimits()
        self._request_plan_guard = request_plan_guard
        self._strict_persistence_readback = strict_persistence_readback
        self._record_evidence = record_evidence
        self._reported_failures: set[str] = set()

    @property
    def producer(self) -> EpisodeReadingProducer:
        """Expose the exact contract used to key and interpret every reading."""
        return self._producer

    def read(
        self,
        projections: Sequence[EditorialGroupProjection],
    ) -> TextEpisodeReadResult:
        """Return demanded readings in canonical episode order."""
        annotation_batch = self._annotations.lines_for(
            tuple(
                dict.fromkeys(
                    asset_id
                    for projection in projections
                    for asset_id in projection.group.candidate_ids
                )
            )
        )
        _validate_annotation_contract(annotation_batch, self._producer)
        lines = annotation_batch.as_mapping()
        facts = EpisodePromptFacts(lines=lines, album_names=self._albums, lean=self._lean)
        identities_by_group, unavailable_by_group = self._identities(projections, lines)
        if self._record_evidence is not None:
            self._record_evidence(_evidence_lines(projections, identities_by_group, lines))
        banked = self._store.readings_for(tuple(identities_by_group.values()))
        banked |= self._served_elsewhere(identities_by_group, banked)
        identities = tuple(identities_by_group.values())
        cache_hits = frozenset(banked)
        # An episode this exact question already failed to read is not asked again: the answer
        # would be the same until the prompt, the evidence or the reader changes, and all three
        # are in the key this refusal is filed under.
        refused = {
            group_id: reason
            for group_id, reason in self._store.refusals_for(identities).items()
            # Filed by the check that refused a quoted sign: asked once more (#3222).
            if WHAT_HAPPENED_REFUSED_BEFORE_QUOTES not in reason
        }
        unavailable_by_group.update(refused)
        missing = tuple(
            (identity, projection.group.candidate_ids)
            for projection in projections
            if (identity := identities_by_group.get(projection.group.group_id)) is not None
            if identity.group_id not in banked and identity.group_id not in refused
        )
        request_scopes = tuple(
            page
            for identity, full_asset_ids in missing
            for page in episode_page_scopes(
                identity,
                full_asset_ids,
                max_assets_per_page=self._limits.max_assets_per_page,
                facts=facts,
                max_prompt_chars=self._limits.max_prompt_chars,
            )
        )
        packs, oversized = pack_episode_scopes(request_scopes, facts, limits=self._limits)
        response_diagnostics: list[EpisodeResponseDiagnostic] = []
        request_plan = EpisodeCacheRequestPlan(
            requested_identities=identities,
            cache_hit_identities=tuple(
                identity
                for identity in identities
                if identity.group_id in banked and identity.group_id not in refused
            ),
            missing_identities=tuple(identity for identity, _membership in missing),
            refused_identities=tuple(
                identity for identity in identities if identity.group_id in refused
            ),
            initial_page_count=len(request_scopes),
            initial_pack_count=len(packs),
            oversized_page_count=len(oversized),
        )
        if self._request_plan_guard is not None:
            self._request_plan_guard(request_plan)
        actual_calls = 0
        unread_answers: dict[tuple[str, int], tuple[str, str]] = {}
        if missing:
            actual_calls = self._fill(
                missing=missing,
                request_scopes=request_scopes,
                packs=packs,
                oversized=oversized,
                facts=facts,
                banked=banked,
                unavailable_by_group=unavailable_by_group,
                diagnostics=response_diagnostics,
                unread_answers=unread_answers,
            )
            self._bank_refusals(missing, banked, unavailable_by_group, unread_answers)
        episodes = _evidence(
            projections, identities_by_group, banked, cache_hits, unavailable_by_group, refused
        )
        warnings = (
            *annotation_batch.warnings,
            *unread_warning(episodes, "full membership retained"),
        )
        provenance = _episode_provenance(episodes, annotation_batch, self._producer)
        return TextEpisodeReadResult(
            episodes=episodes,
            annotation_batch=annotation_batch,
            warnings=warnings,
            actual_calls=actual_calls,
            request_trace=RequestTrace(
                provenance=provenance,
                attached_sheet_hashes=(),
                planned_calls=len(packs),
                actual_calls=actual_calls,
                cache_hit=provenance.cache_hit,
                tile_count=0,
                model=self._producer.model_id,
            ),
            diagnostics=TextEpisodeReadDiagnostics(tuple(response_diagnostics)),
        )

    def _served_elsewhere(
        self,
        identities_by_group: dict[str, EpisodeReadingIdentity],
        banked: Mapping[str, BankedEpisodeReading],
    ) -> dict[str, BankedEpisodeReading]:
        """Readings a wider question already banked for the episodes this one has not.

        The identity of each episode it answers becomes that reading's own, so the evidence
        and everything read back later name the reading that was actually used.
        """
        if self._served_by is None:
            return {}
        wider = {
            group: replace(identity, producer_key=self._served_by.key())
            for group, identity in identities_by_group.items()
            if group not in banked
        }
        found = self._store.readings_for(tuple(wider.values())) if wider else {}
        identities_by_group.update({group: wider[group] for group in found})
        return found

    def _identities(
        self,
        projections: Sequence[EditorialGroupProjection],
        lines: Mapping[str, str],
    ) -> tuple[dict[str, EpisodeReadingIdentity], dict[str, str]]:
        """Key every episode whose complete annotation evidence is present; name the rest."""
        identities_by_group: dict[str, EpisodeReadingIdentity] = {}
        unavailable_by_group: dict[str, str] = {}
        for projection in projections:
            missing_annotations = tuple(
                asset_id
                for asset_id in projection.group.candidate_ids
                if not str(lines.get(asset_id, "")).strip()
            )
            if missing_annotations:
                unavailable_by_group[projection.group.group_id] = (
                    "complete annotation evidence unavailable for "
                    f"{len(missing_annotations)} full episode member(s)"
                )
                continue
            identities_by_group[projection.group.group_id] = (
                EpisodeReadingIdentity.from_annotations(
                    group_id=projection.group.group_id,
                    producer_key=self._producer.key(),
                    annotation_lines={
                        asset_id: lines[asset_id] for asset_id in projection.group.candidate_ids
                    },
                )
            )
        return identities_by_group, unavailable_by_group

    def _fill(
        self,
        *,
        missing,
        request_scopes,
        packs,
        oversized,
        facts,
        banked,
        unavailable_by_group,
        diagnostics,
        unread_answers,
    ) -> int:
        """Ask every missing page, then each still-unread page alone, told what went wrong.

        `unread_answers` ends holding, for each page no answer read, why the last one could
        not be used and what it said.
        """
        page_readings: list[EpisodePageReading] = []
        failed: set[tuple[str, int]] = set()
        for scope in oversized:
            failed.add(_scope_key(scope))
            unavailable_by_group[scope.identity.group_id] = (
                "complete episode annotation evidence exceeds the request limit"
            )
        calls = 0
        _offer_batch(self._requester, packs, facts, self._limits)
        for pack, response in self._read_packs(packs, facts):
            calls += 1
            announce_stage(StageUpdate(Stage.CUT_EVENT_PACKS, done=calls, total=len(packs)))
            fresh = self._record_response(
                pack, response, diagnostics, unavailable_by_group, failed, unread_answers
            )
            page_readings.extend(fresh)
            self._bank_complete(missing, request_scopes, page_readings, banked, fresh)
        for _round in range(self._limits.unread_retry_rounds):
            unread = _unread_scopes(request_scopes, page_readings, failed)
            if not unread:
                break
            retries = tuple((scope,) for scope in unread)
            # A retry is already down to one episode -- the smallest unit this reader
            # ever asks about -- so repeating its own (already too small) estimate just
            # buys the same truncation again. Ask at the full transport ceiling instead:
            # if one episode does not fit that, nothing short of a repair would help.
            # It also says what was wrong with the last answer: the same question at
            # temperature 0 gets the same unusable answer back (#2682).
            problems = {key: problem for key, (problem, _answer) in unread_answers.items()}
            for pack, response in self._read_packs(
                retries, facts, min_tokens=self._limits.max_output_tokens, problems=problems
            ):
                calls += 1
                fresh = self._record_response(
                    pack, response, diagnostics, unavailable_by_group, failed, unread_answers
                )
                page_readings.extend(fresh)
                self._bank_complete(missing, request_scopes, page_readings, banked, fresh)
        return calls

    def _read_packs(self, packs, facts, *, min_tokens: int | None = None, problems=None):
        def read(requester, pack):
            problem = (problems or {}).get(_scope_key(pack[0])) if len(pack) == 1 else None
            return self._ask(requester, pack, facts, min_tokens=min_tokens, problem=problem)

        run = getattr(self._requester, "iter_independent", None)
        if callable(run):
            yield from run(read, packs)
        else:
            for pack in packs:
                yield pack, read(self._requester, pack)

    def _ask(self, requester, pack, facts, *, min_tokens: int | None = None, problem=None):
        budget = episode_completion_budget(pack, self._limits)
        if min_tokens is not None:
            budget = max(budget, min_tokens)
        try:
            return _read_missing(requester, pack, facts, max_tokens=budget, problem=problem)
        except Exception as exc:  # WHY: one failed pack cannot remove other episodes
            return exc

    def _record_response(
        self, pack, response, diagnostics, unavailable_by_group, failed, unread_answers
    ):
        """Mutate diagnostics and semantic state only after returning to the store's thread."""
        if isinstance(response, Exception):
            exc = response
            detail = str(exc).strip() or type(exc).__name__
            reason = f"text episode provider failed ({type(exc).__name__}): {detail}"
            # Without this the run only ever says "no readable episode evidence" (#908).
            if reason not in self._reported_failures:
                self._reported_failures.add(reason)
                logger.warning(reason)
            for scope in pack:
                failed.add(_scope_key(scope))
                unavailable_by_group[scope.identity.group_id] = reason
            return ()
        if response.diagnostic is not None:
            diagnostics.append(response.diagnostic)
        for scope in pack:
            key = _scope_key(scope)
            if key in response.problems:
                unread_answers[key] = (response.problems[key], response.answer)
            else:
                unread_answers.pop(key, None)
        return response.readings

    def _bank_complete(self, missing, request_scopes, page_readings, banked, fresh) -> None:
        # Only an episode a page just arrived for can have become complete; the rest were
        # settled by the pages that came before.
        touched = {reading.scope.identity.group_id for reading in fresh}
        if not touched:
            return
        completed = tuple(
            reading
            for reading in _merge_complete_readings(
                tuple(row for row in missing if row[0].group_id in touched),
                tuple(scope for scope in request_scopes if scope.identity.group_id in touched),
                tuple(
                    reading
                    for reading in page_readings
                    if reading.scope.identity.group_id in touched
                ),
            )
            if reading.identity.group_id not in banked
        )
        if not completed:
            return
        self._store.remember(completed)
        if self._strict_persistence_readback:
            self._verify_readback(completed)
        banked.update({reading.identity.group_id: reading for reading in completed})

    def _bank_refusals(self, missing, banked, unavailable_by_group, unread_answers) -> None:
        """File what this contract could not read, once its retries are spent.

        A provider that never answered has refused nothing: the next run may reach it, so its
        failure is not banked. Everything else is a verdict on this exact question -- a reply
        that could not be used, or evidence that will not fit a request -- and asking it again
        every run costs the same and answers the same. The refusal says what was wrong with
        the last answer and keeps a bounded excerpt of it (#2682).
        """
        refusals = [
            _refusal(identity, reason, unread_answers)
            for identity, _membership in missing
            if identity.group_id not in banked
            if not (reason := unavailable_by_group.get(identity.group_id, _UNUSABLE)).startswith(
                _PROVIDER_FAILED
            )
        ]
        if not refusals:
            return
        logger.warning(
            "%d episode(s) could not be read and will not be asked again until the prompt, "
            "the evidence or the reader changes",
            len(refusals),
        )
        self._store.remember_refusals(refusals)

    def _verify_readback(self, completed: tuple[BankedEpisodeReading, ...]) -> None:
        recalled = self._store.readings_for(tuple(reading.identity for reading in completed))
        matched = sum(recalled.get(reading.identity.group_id) == reading for reading in completed)
        if len(recalled) != len(completed) or matched != len(completed):
            raise RuntimeError(
                "episode persistence readback failed "
                f"(attempted={len(completed)}, read_back={len(recalled)}, "
                f"matched={matched})"
            )


def _evidence_lines(
    projections: Sequence[EditorialGroupProjection],
    identities_by_group: Mapping[str, EpisodeReadingIdentity],
    lines: Mapping[str, str],
) -> tuple[EpisodeEvidenceLines, ...]:
    """The exact evidence each keyed episode was read from, in canonical order."""
    return tuple(
        EpisodeEvidenceLines(
            group_id=projection.group.group_id,
            evidence_key=identity.evidence_key,
            lines=tuple((asset_id, lines[asset_id]) for asset_id in projection.group.candidate_ids),
        )
        for projection in projections
        if (identity := identities_by_group.get(projection.group.group_id)) is not None
    )


def _refusal(
    identity: EpisodeReadingIdentity,
    reason: str,
    unread_answers: Mapping[tuple[str, int], tuple[str, str]],
) -> EpisodeRefusal:
    """The refusal filed for one episode: its reason made specific, and what the reader said."""
    if reason != _UNUSABLE:
        return EpisodeRefusal(identity, reason)
    last = [answer for key, answer in unread_answers.items() if key[0] == identity.group_id]
    if not last:
        return EpisodeRefusal(identity, _unusable("its pages' readings could not be combined"))
    problem, answer = last[-1]
    return EpisodeRefusal(identity, _unusable(problem), answer_excerpt(answer))


def _unusable(problem: str) -> str:
    return f"text episode response was missing or invalid ({problem}); full membership retained"


def answer_excerpt(answer: str, *, limit: int = _EXCERPT_CHARS) -> str:
    """The answer cut to `limit` characters, keeping its start and its end."""
    if len(answer) <= limit:
        return answer
    tail = limit // 4
    return f"{answer[: limit - tail - 3]}...{answer[-tail:]}"


def _unread_scopes(request_scopes, page_readings, failed):
    received = {_scope_key(reading.scope) for reading in page_readings}
    return tuple(
        scope
        for scope in request_scopes
        if _scope_key(scope) not in received and _scope_key(scope) not in failed
    )


def unread_warning(
    episodes: Iterable[EpisodeEditorialEvidence], consequence: str
) -> tuple[str, ...]:
    """The run's one line about demanded episodes left unread, split by when each was refused.

    A refusal is remembered until the prompt, the evidence or the reader changes, so a film
    spanning episodes refused by earlier runs reports them too; counting those as this run's
    failures made the warning grow with the film's span, not with what the run asked.
    """
    unread = [episode for episode in episodes if episode.reading is None]
    if not unread:
        return ()
    remembered = sum(episode.remembered_refusal for episode in unread)
    return (unread_line(len(unread), remembered, consequence),)


def _evidence(
    projections, identities_by_group, banked, cache_hits, unavailable_by_group, remembered
) -> tuple[EpisodeEditorialEvidence, ...]:
    return tuple(
        EpisodeEditorialEvidence(
            projection=projection,
            identity=identities_by_group.get(projection.group.group_id),
            reading=banked.get(projection.group.group_id),
            cache_hit=projection.group.group_id in cache_hits,
            unavailable_reason=(
                None
                if projection.group.group_id in banked
                else unavailable_by_group.get(projection.group.group_id, _UNUSABLE)
            ),
            remembered_refusal=projection.group.group_id not in banked
            and projection.group.group_id in remembered,
        )
        for projection in projections
    )


def _episode_provenance(
    episodes: tuple[EpisodeEditorialEvidence, ...],
    annotation_batch: AnnotationLineBatch,
    producer: EpisodeReadingProducer,
) -> DecisionProvenance:
    identity_material = [
        (
            episode.projection.group.group_id,
            episode.identity.producer_key if episode.identity is not None else "unavailable",
            episode.identity.evidence_key if episode.identity is not None else "unavailable",
        )
        for episode in episodes
    ]
    request_key = sha256(
        json.dumps(identity_material, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()
    return DecisionProvenance(
        pass_name="episode-reading-text",  # noqa: S106 - public editorial pass identity.
        pass_version=producer.prompt_version,
        schema_version=producer.schema_version,
        model_identity=producer.model_id,
        input_ids=annotation_batch.requested_asset_ids,
        sheet_hashes=(),
        request_key=request_key,
        cache_hit=bool(episodes) and all(episode.cache_hit for episode in episodes),
    )


def _offer_batch(requester, packs, facts, limits) -> None:
    """Hand the whole page fan-out to the provider's batch route in one go.

    Every pack carries one or more episodes' own annotation lines and nothing
    else: no pack is shown another pack's answer, which is the property a batch
    needs. The moment inventory next door does not have it -- each of its pages
    is told what the pages before it found -- so it stays a sequence.
    """
    offer = getattr(requester, "prefetch", None)
    if not callable(offer):
        return
    offer(
        tuple(
            (episode_prompt(scope, facts), episode_completion_budget(pack, limits))
            for pack in packs
            for scope in pack
        )
    )


def _read_missing(
    requester: Callable[[str], str],
    scopes: tuple[EpisodeRequestScope, ...],
    facts: EpisodePromptFacts,
    *,
    max_tokens: int,
    problem: str | None = None,
):
    (scope,) = scopes
    prompt = (
        episode_prompt(scope, facts)
        if problem is None
        else episode_retry_prompt(scope, facts, problem)
    )
    budgeted_request = getattr(requester, "request_with_budget", None)
    raw = (
        budgeted_request(
            prompt,
            max_tokens=max_tokens,
            response_format=episode_reading_shape(len(scope.page_asset_ids), lean=facts.lean),
        )
        if callable(budgeted_request)
        else requester(prompt)
    )
    return read_response_result(raw, scopes)


def _scope_key(scope: EpisodeRequestScope) -> tuple[str, int]:
    return scope.identity.group_id, scope.page_number


_Decided = TypeVar("_Decided", EpisodeRepresentative, EpisodeCullDecision)


def _first_per_asset(items: Iterable[_Decided]) -> tuple[_Decided, ...]:
    """The first row naming each asset, in order: a later page never overrides an earlier one."""
    seen: set[str] = set()
    kept: list[_Decided] = []
    for item in items:
        if item.asset_id not in seen:
            seen.add(item.asset_id)
            kept.append(item)
    return tuple(kept)


def _complete_reading(identity, full_asset_ids, ordered) -> BankedEpisodeReading | None:
    """One episode's pages folded into a bankable reading, or None when they contradict."""
    what_happened = bounded_model_text(
        " ".join(reading.what_happened for reading in ordered),
        max_chars=WHAT_HAPPENED_MAX_CHARS,
        quotes=True,
    )
    representatives = _first_per_asset(
        representative for reading in ordered for representative in reading.representatives
    )[:4]
    cull_decisions = _first_per_asset(
        decision for reading in ordered for decision in reading.cull_decisions
    )
    notable_moments = _first_per_asset(
        moment for reading in ordered for moment in reading.notable_moments
    )
    kept = {item.asset_id for item in (*representatives, *notable_moments)}
    if (
        what_happened is None
        or not representatives
        or kept.intersection(decision.asset_id for decision in cull_decisions)
    ):
        return None
    return BankedEpisodeReading(
        identity=identity,
        full_asset_ids=full_asset_ids,
        what_happened=what_happened,
        representatives=representatives,
        cull_decisions=cull_decisions,
        notable_moments=notable_moments,
    )


def _merge_complete_readings(
    missing: tuple[tuple[EpisodeReadingIdentity, tuple[str, ...]], ...],
    request_scopes: tuple[EpisodeRequestScope, ...],
    page_readings: tuple[EpisodePageReading, ...],
) -> tuple[BankedEpisodeReading, ...]:
    scopes_by_group: dict[str, list[EpisodeRequestScope]] = {}
    for scope in request_scopes:
        scopes_by_group.setdefault(scope.identity.group_id, []).append(scope)
    readings_by_group: dict[str, dict[int, EpisodePageReading]] = {}
    for page_reading in page_readings:
        readings_by_group.setdefault(page_reading.scope.identity.group_id, {})[
            page_reading.scope.page_number
        ] = page_reading

    completed: list[BankedEpisodeReading] = []
    for identity, full_asset_ids in missing:
        expected = scopes_by_group.get(identity.group_id, [])
        received = readings_by_group.get(identity.group_id, {})
        if not expected or set(received) != {scope.page_number for scope in expected}:
            continue
        reading = _complete_reading(
            identity, full_asset_ids, tuple(received[scope.page_number] for scope in expected)
        )
        if reading is not None:
            completed.append(reading)
    return tuple(completed)


def _validate_annotation_contract(
    batch: AnnotationLineBatch,
    producer: EpisodeReadingProducer,
) -> None:
    if batch.contract.renderer_version != producer.annotation_renderer_version or frozenset(
        batch.contract.producer_versions
    ) != frozenset(producer.annotation_versions):
        raise ValueError("episode producer does not match the annotation evidence contract")
