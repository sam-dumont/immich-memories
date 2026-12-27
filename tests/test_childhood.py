"""Who is a child on a given day: the birth date first, the role only while nothing disagrees."""

from __future__ import annotations

from datetime import date

import pytest

from immich_memories.people.childhood import child_until


@pytest.mark.parametrize(
    ("born", "role", "until"),
    [
        (date(2015, 3, 10), "son", date(2033, 3, 10)),
        (date(2015, 3, 10), None, date(2033, 3, 10)),
        (date(1980, 3, 10), "son", date(1998, 3, 10)),
        (date(2004, 2, 29), "daughter", date(2022, 3, 1)),
        (None, "son", date.max),
        (None, "my daughter", date.max),
        (None, "son-in-law", None),
        (None, "partner", None),
        (None, "niece", None),
        (None, None, None),
    ],
)
def test_the_birth_date_decides_and_a_childs_role_stands_in_for_it(
    born: date | None, role: str | None, until: date | None
) -> None:
    assert child_until(born, role) == until


def test_a_role_without_a_birth_date_stops_counting_when_something_says_grown_up() -> None:
    assert child_until(None, "son", links=("partner-of",)) is None
    assert child_until(None, "daughter", links=("mother-of", "child-of")) is None
    assert child_until(None, "son", links=("child-of",)) == date.max
    # First seen in 2001, so nobody is a child from 2019 on.
    assert child_until(None, "son", first_month="2001-06") == date(2019, 6, 1)
