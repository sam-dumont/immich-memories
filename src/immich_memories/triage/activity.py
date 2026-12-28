"""Whether the people in a picture are on the move.

The small classifiers of every tier read an activity off each photo and video while the period
is prepared, on the processor and without a language model.
"""

from __future__ import annotations

from collections.abc import Iterable

ACTIVITY_HEAD = "activity"
_LIVELY = frozenset({"celebration", "playing", "performing", "sport-active"})


def is_lively(heads: Iterable[tuple[str, str]]) -> bool:
    """Whether a picture's labels show people on the move; one nobody read doesn't."""
    return dict(heads).get(ACTIVITY_HEAD) in _LIVELY
