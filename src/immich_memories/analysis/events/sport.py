"""What was done on an outing, from the captions its pictures already have."""

from __future__ import annotations

import re
from collections.abc import Iterable

import sqlalchemy as sa

from immich_memories.db import Store
from immich_memories.db.tables import descriptions

# The caption models write English, whatever the film's language is.
_SHOWN = {
    "running": re.compile(r"\b(?:runners?|joggers?|jogging|race bibs?|marathon)\b", re.IGNORECASE),
    "cycling": re.compile(r"\b(?:cyclists?|cycling|bicycles?|bikes?|biking)\b", re.IGNORECASE),
    "hiking": re.compile(r"\b(?:hikers?|hiking|trekking)\b", re.IGNORECASE),
}
_PICTURES = 3
# A bicycle passes at most races: the sport is shown this many times more than any other.
_CLEARLY = 3


def sport_shown(captions: Iterable[str]) -> str:
    """The one sport these captions show, or "". One caption is one picture."""
    said = list(captions)
    counted = sorted(
        (
            (sum(bool(shown.search(text)) for text in said), sport)
            for sport, shown in _SHOWN.items()
        ),
        reverse=True,
    )
    (most, sport), (next_most, _other) = counted[:2]
    return sport if most >= _PICTURES and most >= _CLEARLY * next_most else ""


def captions_of(store: Store, asset_ids: Iterable[str]) -> list[str]:
    """The kept captions of these pictures, one text each. No picture is captioned for this."""
    wanted = sorted(set(asset_ids))
    columns = descriptions.c
    texts: dict[str, str] = {}
    with store.connect() as connection:
        for start in range(0, len(wanted), 500):
            rows = connection.execute(
                sa.select(columns.asset_id, columns.text)
                .where(columns.asset_id.in_(wanted[start : start + 500]))
                .order_by(columns.model)
            )
            for row in rows:
                texts[row.asset_id] = f"{texts.get(row.asset_id, '')} {row.text or ''}"
    return list(texts.values())
