"""The genres Flash's music is drawn from, read from `genre_roster.toml`."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

from immich_memories.audio.style_gate import GATED_STYLES, StyleGate, spoken

# Plainer names a description may give a gated genre.
_ALSO_CALLED = {
    "dnb": ("drum and bass", "drum n bass"),
    "disco": ("nu disco",),
    "punkrock": ("punk",),
    "soca": ("carnival",),
    "hardrock": ("hard rock",),
    "adventurescore": ("epic",),
}


@dataclass(frozen=True)
class Genre:
    """One row of the roster: how it is asked for, and which films may draw it."""

    family: str
    label: str
    instruments: str
    tempo: tuple[int, int]
    keys: tuple[str, ...]
    energy: tuple[str, ...]
    films: frozenset[str]
    gate: str = ""


def _load() -> tuple[dict[str, str], dict[str, Genre]]:
    data = tomllib.loads(Path(__file__).with_name("genre_roster.toml").read_text())
    genres = {
        key: Genre(
            row["family"],
            row["label"],
            row["play"],
            (row["bpm"][0], row["bpm"][1]),
            tuple(row["keys"]),
            tuple(row["energy"].split()),
            frozenset(row["films"].split()),
            row.get("gate", ""),
        )
        for key, row in data["genres"].items()
    }
    return data["families"], genres


# Family name -> what it sounds like, as the text model is told.
FAMILIES, GENRES = _load()


def earned(key: str, gate: StyleGate, mood_folder: str) -> bool:
    """Whether the film may have this genre."""
    row = GENRES[key]
    if gate.refuses(key, row.label, *_ALSO_CALLED.get(key, ())) or any(
        spoken(word) == spoken(row.family) for word in gate.refused
    ):
        return False
    if key in GATED_STYLES:
        return gate.allows(key, mood_folder)
    needs = row.gate
    if not needs:
        return True
    action = needs in ("action", "lively") and gate.action
    return action or (needs in ("party", "lively") and gate.party)


def allowed_phrase(phrase: str, gate: StyleGate, mood_folder: str) -> bool:
    """Whether a style the text model described may be asked for.

    One this owner refused never passes, and a phrase naming a gated genre needs the film to earn it.
    """
    if gate.refuses(phrase):
        return False
    words = spoken(phrase)
    return all(earned(key, gate, mood_folder) for key in _gated() if _names(words, key))


def _gated() -> list[str]:
    return [key for key, row in GENRES.items() if row.gate or key in GATED_STYLES]


def _names(words: str, key: str) -> bool:
    spellings = (key, spoken(GENRES[key].label), *_ALSO_CALLED.get(key, ()))
    return any(re.search(rf"\b{re.escape(name)}\b", words) for name in spellings)
