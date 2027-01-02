"""One photo per burst, not five.

A phone shutter held down produces near-identical frames seconds apart. Nothing
removed them from the photo pool: `deduplicate_by_thumbnails` exists but is only
ever called on video clips, and it clusters on hash distance alone, so pointing
it at photos would merge the same kitchen photographed a month apart.

Measured on a real June pool: 64 of 303 photos are near-duplicates of another
shot within five minutes -- 21% of the pool, in groups of up to five.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from immich_memories.analysis.corpus.asset_merit import ranking_key
from immich_memories.analysis.corpus.duplicate_hashing import hamming_distance
from immich_memories.analysis.facts.clearest_face import FaceView, among, no_faces

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PhotoCandidate:
    """A photo reduced to what burst detection needs."""

    key: str
    taken_at: datetime
    thumbnail_hash: str | None
    score: float = 0.0
    is_favorite: bool = False


def _the_best(burst: list[PhotoCandidate], faces: Callable[[str], FaceView]) -> PhotoCandidate:
    ranks = [ranking_key(p, p.score >= 0) for p in burst]
    lead = max(ranks)
    may_lead = [p for p, rank in zip(burst, ranks, strict=True) if rank == lead]
    if len(may_lead) == 1:
        return may_lead[0]
    clear = among([faces(p.key) for p in may_lead])
    return max(zip(clear, may_lead, strict=True), key=lambda row: (row[0], row[1].score))[1]


def drop_burst_duplicates(
    photos: list[PhotoCandidate],
    *,
    window_seconds: float,
    hash_threshold: int,
    report: bool = True,
    faces: Callable[[str], FaceView] = no_faces,
) -> list[str]:
    """Keep the best-scored photo from each burst, in input order.

    A burst is photos taken within ``window_seconds`` of each other whose
    thumbnails are within ``hash_threshold`` bits. Both conditions are required:
    time alone would collapse a busy minute at a party, and similarity alone
    would merge the same room across months.

    A photo with no thumbnail hash is always kept. Redundancy is measured, never
    assumed -- a missing thumbnail says nothing about the picture.

    Best means the owner's mark first, then the people it shows, then score. A burst that
    contains the starred frame keeps that frame, whatever the sharper ones measure. ``faces``
    is asked only about photos of a burst: it may have to read them. A score below zero is a
    photo that stands behind every other one.
    """
    if not photos:
        return []

    by_time = sorted((p for p in photos if p.thumbnail_hash), key=lambda p: p.taken_at)

    superseded: set[str] = set()
    for index, candidate in enumerate(by_time):
        if candidate.key in superseded:
            continue
        burst = _burst_starting_at(by_time, index, window_seconds, hash_threshold, superseded)
        if len(burst) > 1:
            best = _the_best(burst, faces)
            superseded.update(p.key for p in burst if p.key != best.key)

    if report:
        _report_drops(len(superseded), len(photos), window_seconds)
    return [p.key for p in photos if p.key not in superseded]


def _report_drops(dropped: int, total: int, window_seconds: float) -> None:
    if dropped:
        logger.info(
            "Burst de-duplication: %d of %d photos dropped as near-identical frames within %.0fs",
            dropped,
            total,
            window_seconds,
        )


_BurstKey = tuple[tuple[PhotoCandidate, ...], float, int]


class BurstDeduplicator:
    """Reuse identical burst decisions within one film, reporting each input only once."""

    def __init__(self) -> None:
        self._kept: dict[_BurstKey, tuple[str, ...]] = {}
        self._reported: set[_BurstKey] = set()

    def keep(
        self,
        photos: list[PhotoCandidate],
        *,
        window_seconds: float,
        hash_threshold: int,
        report: bool = True,
        faces: Callable[[str], FaceView] = no_faces,
    ) -> list[str]:
        """Changed pictures, merit, hashes or thresholds get a fresh decision."""
        key = tuple(photos), window_seconds, hash_threshold
        if key not in self._kept:
            self._kept[key] = tuple(
                drop_burst_duplicates(
                    photos,
                    window_seconds=window_seconds,
                    hash_threshold=hash_threshold,
                    report=False,
                    faces=faces,
                )
            )
        kept = self._kept[key]
        if report and key not in self._reported:
            _report_drops(len(photos) - len(kept), len(photos), window_seconds)
            self._reported.add(key)
        return list(kept)


def _burst_starting_at(
    by_time: list[PhotoCandidate],
    index: int,
    window_seconds: float,
    hash_threshold: int,
    superseded: set[str],
) -> list[PhotoCandidate]:
    """Photos from `index` onward that belong to the same burst as it."""
    first = by_time[index]
    burst = [first]
    for other in by_time[index + 1 :]:
        if (other.taken_at - first.taken_at).total_seconds() > window_seconds:
            break  # sorted by time: nothing further can be in this burst
        if other.key in superseded:
            continue
        distance = hamming_distance(first.thumbnail_hash or "", other.thumbnail_hash or "")
        if distance <= hash_threshold:
            burst.append(other)
    return burst
