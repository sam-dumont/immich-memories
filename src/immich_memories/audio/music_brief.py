"""What the film's song should be, from the film's own facts (#3133).

The genre roster is `genre_roster.toml`. Energy and the content gate say which genres a film may
have; then the families a text model named narrow them, or without one the kind of film does. The
take's seed draws a family, the model's best match most often, and then a genre inside it;
both lean away from what the last films played. A style the model described in its own words wins over the draw. No model is needed.

Nothing here holds a person, place, album or asset: the theme and reasons come from kinds and
the season, and a style the text model described in its own words is sent to the generator but
left out of the evidence.
"""

from __future__ import annotations

import json
import random
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from immich_memories.audio.film_mood import (
    FilmFacts,
    level_of,
    style_gate_for,
)
from immich_memories.audio.generators.ace_step_captions import MOOD_PROFILES
from immich_memories.audio.generators.flash_tempo import tempo_band
from immich_memories.audio.genre_roster import GENRES, allowed_phrase, earned
from immich_memories.audio.mood_analyzer import MOOD_FOLDERS, VideoMood
from immich_memories.audio.style_gate import StyleGate
from immich_memories.security import write_secret_file
from immich_memories.tracking import timing

BRIEF_FILE = "music-brief.private.json"
# Stored in place of a style the text model wrote, which may quote a place or a name.
_OWN_WORDS = "a style the text model described"
# A film this full of its own sound is taken to be music being played: a concert, a dance.
_LIVE_MUSIC_SHARE = 0.5
_SEASONAL = {
    "summer": {"citypop", "surfrock", "sunshinepop", "cumbia", "soca", "reggae", "ska"},
    "winter": {"neosoul", "swing", "piano", "gospel"},
    "autumn": {"indiefolk", "americana", "neosoul", "chamberfolk"},
    "spring": {"indiepop", "bossanova", "sunshinepop", "gypsyjazz"},
}
_IN_SEASON = 1.5
# A genre one of the last films played comes back this much less often.
_HEARD_LATELY = 0.2
_LATELY = 8
# Each family the model named is drawn this many times less often than the one before it.
_NEXT_FAMILY = 3
# A family one of the last films played comes back this much less often.
_FAMILY_HEARD_LATELY = 0.4

_CURVES = {
    "low": ("soft opening", "gentle swell", "soft close"),
    "medium": ("soft opening", "steady build", "full peak", "gentle close"),
    "high": ("bright opening", "driving build", "full-power peak", "release"),
}


@dataclass(frozen=True)
class MusicBrief:
    """One film's song, as plain data."""

    genre: str
    style: str
    instruments: str
    mood: str
    bpm: int
    tempo_range: tuple[int, int]
    key_scale: str
    energy_curve: tuple[str, ...]
    theme: str
    reasons: tuple[str, ...]
    chosen_by: str
    shortlist: tuple[str, ...]
    model_families: tuple[str, ...]
    seed: int
    # What the song misses because the service that made it is older than the app.
    service_note: str = ""

    @property
    def genre_label(self) -> str:
        row = GENRES.get(self.genre)
        return row.label if row else _OWN_WORDS

    def evidence(self) -> dict[str, Any]:
        """The brief as it is stored and reported: no words the text model wrote."""
        return {
            "genre": self.genre,
            "style": self.genre_label,
            "chosen_by": self.chosen_by,
            "reasons": list(self.reasons),
            "theme": self.theme,
            "mood": self.mood,
            "instruments": self.instruments,
            "energy_curve": list(self.energy_curve),
            "bpm": self.bpm,
            "tempo_range": list(self.tempo_range),
            "key_scale": self.key_scale,
            "shortlist": list(self.shortlist),
            "model_families": list(self.model_families),
            "seed": self.seed,
            **({"service_note": self.service_note} if self.service_note else {}),
        }


@dataclass(frozen=True)
class BriefChoices:
    """What one film may be asked to play; a take's seed draws its brief from it."""

    mood: str
    level: str
    theme: str
    reasons: tuple[str, ...]
    # The genres that fit, each with its weight in the draw.
    weights: tuple[tuple[str, float], ...]
    model_families: tuple[str, ...] = ()
    # Set when the model's families narrowed the shortlist.
    narrowed: bool = False
    described: str = ""
    # How much more or less often than usual a family is drawn; 1 when not listed.
    family_weights: tuple[tuple[str, float], ...] = ()

    @property
    def shortlist(self) -> tuple[str, ...]:
        return tuple(key for key, _ in self.weights)

    def _draw_genre(self, rng: random.Random) -> str:
        """A family first, so a family with many genres is not drawn more for it."""
        inside: dict[str, list[tuple[str, float]]] = {}
        for key, weight in self.weights:
            inside.setdefault(GENRES[key].family, []).append((key, weight))
        if self.narrowed:
            ranked = [name for name in dict.fromkeys(self.model_families) if name in inside]
            shares = [_NEXT_FAMILY**-place for place in range(len(ranked))]
        else:
            ranked, shares = list(inside), [1] * len(inside)
        leaning = dict(self.family_weights)
        shares = [
            share * leaning.get(name, 1.0) for name, share in zip(ranked, shares, strict=True)
        ]
        keys, weights = zip(*inside[rng.choices(ranked, weights=shares)[0]], strict=True)
        return rng.choices(keys, weights=weights)[0]

    def draw(self, seed: int) -> MusicBrief:
        """This film's song for this seed: the same seed draws the same song."""
        rng = random.Random(seed)  # noqa: S311  # nosec B311 - a musical choice, not a secret
        key = self._draw_genre(rng)
        row = GENRES[key]
        mode = MOOD_PROFILES[self.mood].mode
        scale = rng.choice([k for k in row.keys if k.endswith(mode)] or list(row.keys))
        if self.described:
            key, style, instruments = "custom", self.described, ""
            low, high = tempo_band(self.mood)
            chosen_by = "reader"
        else:
            style, instruments = row.label, row.instruments
            low, high = row.tempo
            chosen_by = "model" if self.narrowed else "facts"
        position = {"low": 0.2, "medium": 0.5, "high": 0.8}[self.level]
        return MusicBrief(
            genre=key,
            style=style,
            instruments=instruments,
            mood=self.mood,
            bpm=round(low + (high - low) * position),
            tempo_range=(low, high),
            key_scale=scale,
            energy_curve=_CURVES[self.level],
            theme=self.theme,
            reasons=self.reasons,
            chosen_by=chosen_by,
            shortlist=self.shortlist,
            model_families=self.model_families,
            seed=seed,
        )


def _kind(facts: FilmFacts) -> tuple[str, str]:
    """The kind of film the roster is asked about, and the words that say it."""
    memory, occasions = facts.memory_type, set(facts.occasions)
    if memory == "year_in_review":
        return "year", "a year in review"
    if "birthday" in occasions:
        return "birthday", "a birthday"
    if memory in ("holiday", "special_day"):
        return "celebration", "a celebration"
    if memory == "trip" or occasions & {"trip", "leg"}:
        return "trip", "a trip"
    if occasions & {"visit", "event"}:
        return "gathering", "visits and get-togethers"
    if memory == "on_this_day":
        return "memory", "this day over the years"
    return "ordinary", "an ordinary stretch"


def _theme(kind: str, season: str | None) -> str:
    if kind in ("year", "memory", "birthday"):
        return {
            "year": "a year looking back",
            "memory": "this day over the years",
            "birthday": "a birthday",
        }[kind]
    if kind == "gathering":
        return " ".join(filter(None, (season, "visits and get-togethers")))
    if kind == "ordinary":
        return " ".join(filter(None, ("everyday", season, "life")))
    article = "an" if season == "autumn" else "a"
    return " ".join(filter(None, (article, season, kind)))


def _level(facts: FilmFacts, mood: str, detail: VideoMood | None) -> str:
    level = level_of(MOOD_PROFILES[mood].energy) if detail is None else detail.energy_level
    # A film whose pictures look still stays short of loud, whatever the model says.
    still = facts.liveliness is not None and level_of(facts.liveliness) == "low"
    return "medium" if still and level == "high" else level


def _weight(key: str, season: str | None, recent: Sequence[str]) -> float:
    weight = _IN_SEASON if key in _SEASONAL.get(season or "", ()) else 1.0
    return weight * _HEARD_LATELY if key in recent else weight


def _playable(level: str, gate: StyleGate, folder: str) -> list[str]:
    """The genres whose energy the film has and whose gate it earned."""
    return [key for key, row in GENRES.items() if level in row.energy and earned(key, gate, folder)]


def _live(facts: FilmFacts, level: str) -> bool:
    return level != "low" and facts.share(facts.with_music) >= _LIVE_MUSIC_SHARE


def _of_the_kind(facts: FilmFacts, level: str, playable: list[str]) -> list[str]:
    """Those the kind of film calls for, or all when they are fewer than the last films it
    remembers: those would play the same few again."""
    kind = "live" if _live(facts, level) else _kind(facts)[0]
    called_for = [key for key in playable if kind in GENRES[key].films]
    return called_for if len(called_for) >= _LATELY else playable


def _family_weights(recent: Sequence[str]) -> tuple[tuple[str, float], ...]:
    played = {GENRES[key].family for key in recent if key in GENRES}
    return tuple((family, _FAMILY_HEARD_LATELY) for family in sorted(played))


def brief_for(
    facts: FilmFacts,
    mood: str,
    *,
    detail: VideoMood | None = None,
    gate: StyleGate | None = None,
    recent: Sequence[str] = (),
    refused: Iterable[str] = (),
) -> BriefChoices:
    """What a film of these facts and this music mood may be asked to play.

    ``detail`` is the text model's judgment when one answered; ``gate`` defaults to what the
    facts earn; ``recent`` are the genres the last films played, ``refused`` those this owner
    never wants.
    """
    level, folder = _level(facts, mood, detail), MOOD_FOLDERS.get(mood, mood)
    gate = style_gate_for(facts, folder, refused) if gate is None else gate
    # Refusing a lot leaves a film with a genre of another energy rather than with no song.
    playable = _playable(level, gate, folder) or [k for k in GENRES if earned(k, gate, folder)]
    if not playable:
        raise ValueError("audio.refused_genres leaves no genre to play")
    families = tuple(detail.genre_families) if detail else ()
    named = [key for key in playable if GENRES[key].family in families]
    fitting = named or _of_the_kind(facts, level, playable)
    phrase = (detail.specific_style or "") if detail else ""
    kind, said = _kind(facts)
    reasons = [said]
    if facts.season:
        reasons.append(facts.season)
    if facts.shots:
        moving = f"{facts.moving} of {facts.shots} shots move"
        reasons.extend((moving, f"{facts.with_music} with music in their sound"))
    reasons.append(f"{level} energy")
    return BriefChoices(
        mood=mood,
        level=level,
        theme=_theme(kind, facts.season),
        reasons=tuple(reasons),
        weights=tuple((key, _weight(key, facts.season, recent)) for key in fitting),
        model_families=families,
        narrowed=bool(named),
        family_weights=_family_weights(recent),
        described=phrase if phrase and allowed_phrase(phrase, gate, folder) else "",
    )


def _recent_genres(attempt: Path | None) -> tuple[str, ...]:
    """The genres of the last films' briefs, from the attempts kept beside this one."""
    if attempt is None or Path(attempt).parent.name != "attempts":
        return ()
    stored = Path(attempt).parent.parent.parent.glob(f"*/attempts/*/{BRIEF_FILE}")
    genres = []
    for path in sorted(stored, key=lambda p: p.stat().st_mtime, reverse=True)[:_LATELY]:
        try:
            genres.append(str(json.loads(path.read_text())["genre"]))
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return tuple(genres)


def film_brief(
    facts: FilmFacts,
    attempt: Path | None,
    *,
    mood: str,
    detail: VideoMood | None = None,
    refused: Iterable[str] = (),
) -> BriefChoices:
    """The choices for the film about to be scored."""
    return brief_for(facts, mood, detail=detail, recent=_recent_genres(attempt), refused=refused)


def record_brief(brief: MusicBrief | None, attempt: Path | None) -> None:
    """Keep what the generator was asked for with the attempt and with the run's report."""
    if brief is None:
        return
    record = brief.evidence()
    if attempt:
        write_secret_file(Path(attempt) / BRIEF_FILE, json.dumps(record, indent=2))
    if collected := timing.active():
        collected.diagnostics["music"] = record


def music_brief_note(attempt: Path) -> str:
    """One line for `runs why`, or nothing when no brief was sent to a generator."""
    try:
        record = json.loads((attempt / BRIEF_FILE).read_text())
        reasons = "; ".join(record["reasons"])
        allowed = ", ".join(record["model_families"]) or "no model answer"
        return (
            f"Music brief: {record['style']} for {record['theme']} ({reasons}); "
            f"drawn from {len(record['shortlist'])} genres: {', '.join(record['shortlist'])}; "
            f"model families: {allowed}; seed {record['seed']}"
            f"{'. ' + note if (note := record.get('service_note')) else ''}"
        )
    except (OSError, ValueError, KeyError, TypeError):
        return ""
