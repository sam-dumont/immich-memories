"""Until when someone in the people file is a child, for a request that leaves children out."""

from __future__ import annotations

import re
from collections.abc import Collection
from datetime import date

GROWN_UP_AT = 18
# A role that says child. A nephew or a niece may be any age, so neither does.
_CHILD_ROLES = frozenset(
    {
        "child",
        "son",
        "daughter",
        "baby",
        "grandchild",
        "grandson",
        "granddaughter",
        "stepchild",
        "stepson",
        "stepdaughter",
    }
)
# A partner or a child of their own says somebody has grown up.
_GROWN_UP_LINKS = frozenset(
    {"partner-of", "spouse-of", "parent-of", "mother-of", "father-of", "grandparent-of"}
)


def child_until(
    birth_date: date | None,
    role: str | None,
    *,
    first_month: str | None = None,
    links: Collection[str] = (),
) -> date | None:
    """The day someone stops being a child; None when nothing says they were one.

    The birth date decides: a grown man the household calls "son" is no child. Without one, a
    child's role counts until something says otherwise: a partner or a child of their own, or 18
    years since their first picture (`first_month`, "YYYY-MM").
    """
    if birth_date is not None:
        return _years_after(birth_date, GROWN_UP_AT)
    words = set(re.findall(r"[a-z]+", (role or "").lower()))
    if not words & _CHILD_ROLES or "law" in words or _GROWN_UP_LINKS.intersection(links):
        return None
    try:
        return _years_after(date.fromisoformat(f"{first_month}-01"), GROWN_UP_AT)
    except ValueError:
        return date.max


def _years_after(day: date, years: int) -> date:
    try:
        return day.replace(year=day.year + years)
    except ValueError:
        # Born on 29 February: the birthday in a common year is 1 March, a day later at most.
        return date(day.year + years, 3, 1)
