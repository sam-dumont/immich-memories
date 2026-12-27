"""How long the film of a candidate will roughly run, before anything of it is read.

The choice of tonight's film goes by what each candidate can show. A detector knows the dates and
how many pictures there are, and nothing more, so this is a guess: the length its kind of film
aims for, or less when its pictures can't fill that. The cut decides the real length, and
`cli/thin_film.py` still declines one that comes out too thin.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, time

from immich_memories.automation.candidates import CandidateCategory, MemoryCandidate
from immich_memories.planning.memory_length import default_duration_for_type
from immich_memories.timeperiod import DateRange

# Seconds of film a picture stands for, repeats counted in. A single day repeats itself more.
_PER_PICTURE = 1.0
_PER_PICTURE_OF_ONE_DAY = 0.5
# A special day was picked for what happened on it, so more of it differs; its films still stay
# around 50 seconds, far under the three minutes its preset allows.
_PER_PICTURE_OF_A_SPECIAL_DAY = 0.75
_SPECIAL_DAY_SECONDS = 50.0
_PICTURES_OF_ONE_MINUTE = round(60 / _PER_PICTURE)
# Where a year's candidate says what `spread_over_months` answered.
SPREAD_PICTURES = "spread_pictures"

# Candidates that go by a name of their own and are sized as another kind.
_SIZED_AS = {
    "monthly_backfill": "monthly_highlights",
    "person_monthly": "monthly_highlights",
    "album": "trip",
}


def expected_seconds(candidate: MemoryCandidate) -> float:
    """Roughly how long this candidate's film will run."""
    aimed = _aimed_seconds(candidate)
    if candidate.category is CandidateCategory.ON_THIS_DAY:
        # It counts the years that have the month, not the pictures of the day.
        return aimed
    # A year's detector says how its pictures are spread; the others only know how many.
    pictures = candidate.extra_params.get(SPREAD_PICTURES, candidate.asset_count)
    return min(aimed, _seconds_per_picture(candidate) * pictures)


def _seconds_per_picture(candidate: MemoryCandidate) -> float:
    if candidate.category is CandidateCategory.EMERGENT_DAY:
        return _PER_PICTURE_OF_A_SPECIAL_DAY
    one_day = candidate.date_range_start == candidate.date_range_end
    return _PER_PICTURE_OF_ONE_DAY if one_day else _PER_PICTURE


def spread_over_months(per_month: Iterable[int]) -> int:
    """A year's pictures, none of its months counted past the minute it can have in the film."""
    return sum(min(_PICTURES_OF_ONE_MINUTE, pictures) for pictures in per_month)


def filled_share(candidate: MemoryCandidate) -> float:
    """How much of its own kind's length its pictures can fill: a year of sixty pictures is a
    tenth of a year film."""
    aimed = _aimed_seconds(candidate)
    return expected_seconds(candidate) / aimed if aimed > 0 else 0.0


def _aimed_seconds(candidate: MemoryCandidate) -> float:
    if candidate.category is CandidateCategory.EMERGENT_DAY:
        return _SPECIAL_DAY_SECONDS
    first, last = candidate.date_range_start, candidate.date_range_end
    kind = _SIZED_AS.get(candidate.memory_type, candidate.memory_type)
    window = DateRange(datetime.combine(first, time.min), datetime.combine(last, time.max))
    return default_duration_for_type(kind, window) or 0.0
