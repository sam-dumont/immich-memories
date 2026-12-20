"""The one list of film kinds. The API validates against it and the page renders it.

The payload key stays `features`: old rows carry the older, finer slugs, and the report lists
any slug it does not know as-is.
"""

from __future__ import annotations

FEATURES: dict[str, str] = {
    "period": "Period films (year, month, season)",
    "people": "People films (one person or several)",
    "trips": "Trip films",
    "albums": "Album films",
    "special_days": "Special days (birthdays, holidays, on this day)",
}

FEATURE_SLUGS = frozenset(FEATURES)
