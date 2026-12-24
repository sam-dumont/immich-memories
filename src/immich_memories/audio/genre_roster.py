"""The genres Flash's music is drawn from, read from `genre_roster.toml`."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

from immich_memories.audio.style_gate import GATED_STYLES, StyleGate

# Ruled out whoever asks for it: metal, goa and trance, smooth jazz.
_REFUSED = re.compile(
    r"metal(core)?\b|\bthrash|grindcore|deathcore|\bdjent|\bgoa\b|trance\b|hardstyle"
    r"|\bgabber|hardcore|speedcore|smooth[ -]jazz"
)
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
    # [kept, rated] in listening.
    heard: tuple[int, int] = (0, 0)
    often: float = 1.0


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
            tuple(row.get("heard", (0, 0))),
            row.get("often", 1.0),
        )
        for key, row in data["genres"].items()
    }
    return data["families"], genres


# Family name -> what it sounds like, as the text model is told.
FAMILIES, GENRES = _load()


def earned(key: str, gate: StyleGate, mood_folder: str) -> bool:
    """Whether the film may have this genre."""
    if key in GATED_STYLES:
        return gate.allows(key, mood_folder)
    needs = GENRES[key].gate
    if not needs:
        return True
    action = needs in ("action", "lively") and gate.action
    return action or (needs in ("party", "lively") and gate.party)


def _spaced(words: str) -> str:
    return words.lower().replace("-", " ")


def allowed_phrase(phrase: str, gate: StyleGate, mood_folder: str) -> bool:
    """Whether a style the text model described may be asked for.

    Refused styles never pass, and a phrase naming a gated genre needs the film to earn it.
    """
    words = _spaced(phrase)
    if _REFUSED.search(phrase.lower()) or _REFUSED.search(words):
        return False
    return all(earned(key, gate, mood_folder) for key in _gated() if _names(words, key))


def _gated() -> list[str]:
    return [key for key, row in GENRES.items() if row.gate or key in GATED_STYLES]


def _names(words: str, key: str) -> bool:
    spellings = (key, _spaced(GENRES[key].label), *_ALSO_CALLED.get(key, ()))
    return any(re.search(rf"\b{re.escape(name)}\b", words) for name in spellings)
