"""Event-driven candidate detectors: TripDetector, ActivityBurstDetector, MultiPersonDetector."""

from __future__ import annotations

import calendar
import itertools
import logging
import operator
from datetime import date, timedelta
from typing import Any

from immich_memories.api.models import Asset
from immich_memories.automation.album_trips import AlbumTrips
from immich_memories.automation.candidates import (
    CandidateCategory,
    MemoryCandidate,
    explain_empty,
    make_memory_key,
)
from immich_memories.automation.closeness import group_weight
from immich_memories.automation.reasons import because
from immich_memories.config.loader import Config
from immich_memories.unfinished_period import is_finished

logger = logging.getLogger(__name__)


# WHY: a week's wait avoids a film of a trip still in progress, or not uploaded yet
DAYS_AFTER_A_TRIP = 7


class TripDetector:
    """Detect trip-based memory candidates from GPS-tagged assets."""

    def detect(
        self,
        assets_by_month: dict[str, int],
        people: list[Any],
        generated_keys: set[str],
        config: Config,
        today: date,
        assets: list[Asset] | None = None,
        notes: list[str] | None = None,
        album_trips: AlbumTrips | None = None,
    ) -> list[MemoryCandidate]:
        """Emit candidates for detected trips that haven't been generated yet.

        A trip an album film was already made of (``album_trips``) has its film.
        """
        trips_cfg = config.trips
        if trips_cfg.homebase_latitude == trips_cfg.homebase_longitude == 0.0:
            return explain_empty([], notes, because("No trip film: the home base is not set"))
        if assets is None:
            return explain_empty([], notes, because("No trip film: no location data was available"))

        # Lazy import to avoid circular deps and keep module lightweight
        from immich_memories.analysis.places.trip_detection import detect_trips, geocoder_for

        trips = detect_trips(
            assets=assets,
            home_lat=trips_cfg.homebase_latitude,
            home_lon=trips_cfg.homebase_longitude,
            min_distance_km=trips_cfg.min_distance_km,
            min_duration_days=trips_cfg.min_duration_days,
            max_gap_days=trips_cfg.max_gap_days,
            geocoder=geocoder_for(config),
        )

        candidates: list[MemoryCandidate] = []
        for trip in trips:
            days_since = (today - trip.end_date).days
            if days_since < DAYS_AFTER_A_TRIP:
                continue

            key = make_memory_key("trip", trip.start_date, trip.end_date)
            if key in generated_keys:
                continue
            if album_trips and album_trips.trip_already_filmed((trip.start_date, trip.end_date)):
                continue

            trip_days = (trip.end_date - trip.start_date).days + 1
            score = 0.75 * min(1.0, trip_days / 14) * min(1.0, trip.asset_count / 200)
            reason = because(
                "{days}-day trip to {place}, {count} assets",
                days=trip_days,
                place=trip.location_name,
                count=trip.asset_count,
            )

            candidates.append(
                MemoryCandidate(
                    memory_type="trip",
                    category=CandidateCategory.TRIP,
                    date_range_start=trip.start_date,
                    date_range_end=trip.end_date,
                    person_names=[],
                    memory_key=key,
                    score=score,
                    reason=reason,
                    asset_count=trip.asset_count,
                    extra_params={"location_name": trip.location_name},
                ),
            )

        return explain_empty(
            candidates,
            notes,
            because(
                "No trip film: no unfilmed trip meets the distance and duration rules and ended at least seven days ago"
            ),
        )


def _month_end(year: int, month: int) -> date:
    if month == 12:
        return date(year, 12, 31)
    return date(year, month + 1, 1) - timedelta(days=1)


def _check_burst(
    month_key: str,
    avg: float,
    count: int,
    threshold: float,
    generated_keys: set[str],
) -> MemoryCandidate | None:
    """Build a burst candidate if this month exceeds the threshold."""
    ratio = count / avg
    if ratio <= threshold:
        return None

    year, month = int(month_key[:4]), int(month_key[5:7])
    start = date(year, month, 1)
    end = _month_end(year, month)

    key = make_memory_key("monthly_highlights", start, end)
    if key in generated_keys:
        return None

    return MemoryCandidate(
        memory_type="monthly_highlights",
        category=CandidateCategory.ACTIVITY_BURST,
        date_range_start=start,
        date_range_end=end,
        person_names=[],
        memory_key=key,
        score=0.7 * min(1.0, ratio / threshold),
        reason=because(
            "{ratio}x average activity ({count} assets vs {average} avg)",
            ratio=f"{ratio:.1f}",
            count=count,
            average=f"{avg:.0f}",
        ),
        asset_count=count,
    )


class ActivityBurstDetector:
    """Detect months with unusually high activity compared to rolling average."""

    _DEFAULT_BURST_THRESHOLD = 2.0

    def detect(
        self,
        assets_by_month: dict[str, int],
        people: list[Any],
        generated_keys: set[str],
        config: Config,
        today: date,
        burst_threshold: float | None = None,
        notes: list[str] | None = None,
    ) -> list[MemoryCandidate]:
        """Emit monthly_highlights candidates for burst months in the last 12 months."""
        threshold = burst_threshold or self._DEFAULT_BURST_THRESHOLD
        if len(assets_by_month) < 2:
            return explain_empty(
                [], notes, because("No busy month film: at least two months of history are needed")
            )

        # WHY: only detect bursts in last 12 months — older content is for manual exploration
        cutoff_key = f"{today.year - 1}-{today.month:02d}"
        # The month in progress is not a month yet: a film of its first days under the
        # whole month's key would stand in for the real one when it ends.
        current_key = f"{today.year}-{today.month:02d}"
        sorted_months = sorted(assets_by_month.keys())
        candidates: list[MemoryCandidate] = []

        for i, month_key in enumerate(sorted_months):
            if month_key < cutoff_key or month_key >= current_key:
                continue
            year, month = (int(part) for part in month_key.split("-"))
            if not is_finished(date(year, month, calendar.monthrange(year, month)[1]), today):
                continue

            window = sorted_months[max(0, i - 12) : i]
            if not window:
                continue

            avg = sum(assets_by_month[m] for m in window) / len(window)
            if avg == 0:
                continue

            candidate = _check_burst(
                month_key,
                avg,
                assets_by_month[month_key],
                threshold,
                generated_keys,
            )
            if candidate:
                candidates.append(candidate)

        return explain_empty(
            candidates,
            notes,
            because(
                "No busy month film: no unfilmed month in the last year exceeds {ratio} times its earlier monthly average",
                ratio=f"{threshold:g}",
            ),
        )


class MultiPersonDetector:
    """Detect pairs of people who appear together frequently."""

    BASE_SCORE = 0.55
    MIN_SHARED_ASSETS = 50
    MIN_WINDOW_SHARED = 10
    TOP_PAIRS = 3

    def _shared(
        self,
        person_a: Any,
        person_b: Any,
        counts: dict[str, int],
        shared_counts: dict[tuple[str, str], int] | None,
    ) -> int | None:
        """The pair's shared figure, or None when it is too small for a film."""
        if shared_counts is None:
            estimated = int(min(counts.get(person_a.id, 0), counts.get(person_b.id, 0)) * 0.3)
            return estimated if estimated >= self.MIN_SHARED_ASSETS else None
        # WHY: a pair with no picture together in the year the film reads has no film (#2182)
        key = (min(person_a.id, person_b.id), max(person_a.id, person_b.id))
        shared = shared_counts.get(key, 0)
        return shared if shared >= self.MIN_WINDOW_SHARED else None

    def detect(
        self,
        assets_by_month: dict[str, int],
        people: list[Any],
        generated_keys: set[str],
        config: Config,
        today: date,
        person_asset_counts: dict[str, int] | None = None,
        shared_counts: dict[tuple[str, str], int] | None = None,
        closeness: dict[str, float] | None = None,
        notes: list[str] | None = None,
    ) -> list[MemoryCandidate]:
        """Propose multi_person memories for pairs who frequently appear together.

        ``person_asset_counts`` and ``shared_counts`` are last year's pictures, the year the
        film reads: each person's, and each pair's together (sorted id pair). Without
        ``shared_counts`` the shared figure is estimated from the individual counts.
        """
        counts = person_asset_counts or {}
        if not counts:
            return explain_empty(
                [],
                notes,
                because(
                    "No people together film: fewer than two named people have pictures in the previous year"
                ),
            )

        # Top 10 named people with thumbnails, sorted by asset count
        visible = [p for p in people if p.name and getattr(p, "thumbnail_path", None)]
        visible.sort(key=lambda p: counts.get(p.id, 0), reverse=True)
        top = visible[:10]

        if len(top) < 2:
            return explain_empty(
                [],
                notes,
                because(
                    "No people together film: fewer than two named people have pictures in the previous year"
                ),
            )

        year = today.year - 1
        start = date(year, 1, 1)
        end = date(year, 12, 31)

        scored_pairs: list[tuple[float, Any, Any, int]] = []
        for person_a, person_b in itertools.combinations(top, 2):
            estimated_shared = self._shared(person_a, person_b, counts, shared_counts)
            if estimated_shared is None:
                continue

            names_sorted = sorted([person_a.name.lower(), person_b.name.lower()])
            mem_key = make_memory_key("multi_person", start, end, names_sorted)

            if mem_key in generated_keys:
                continue

            pair_score = (
                self.BASE_SCORE
                * min(1.0, estimated_shared / 500)
                * group_weight([person_a.id, person_b.id], closeness)
            )
            scored_pairs.append((pair_score, person_a, person_b, estimated_shared))

        # Sort by score descending, take top pairs
        scored_pairs.sort(key=operator.itemgetter(0), reverse=True)

        candidates: list[MemoryCandidate] = []
        for pair_score, person_a, person_b, estimated_shared in scored_pairs[: self.TOP_PAIRS]:
            names_sorted = sorted([person_a.name.lower(), person_b.name.lower()])
            mem_key = make_memory_key("multi_person", start, end, names_sorted)

            # Display names in original case
            display_names = sorted([person_a.name, person_b.name])
            reason = because(
                "{first} & {second} together, ~{count} shared moments",
                first=display_names[0],
                second=display_names[1],
                count=estimated_shared,
            )

            candidates.append(
                MemoryCandidate(
                    memory_type="multi_person",
                    category=CandidateCategory.MULTI_PERSON,
                    date_range_start=start,
                    date_range_end=end,
                    person_names=display_names,
                    memory_key=mem_key,
                    score=round(pair_score, 3),
                    reason=reason,
                    asset_count=estimated_shared,
                ),
            )

        return explain_empty(
            candidates,
            notes,
            because(
                "No people together film: no unfilmed pair has enough shared pictures in the previous year"
            ),
        )
