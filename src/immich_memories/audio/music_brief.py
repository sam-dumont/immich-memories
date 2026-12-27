"""What the film's song should be, from the film's own facts (#3133).

The genre roster is `genre_roster.toml`. Energy and the content gate say which genres a film may
have; then the families a text model named narrow them, or without one the kind of film does. The
take's seed draws a family, the model's best match most often, and then a genre inside it,
weighted by listening tests; both lean away from what the last films played. A style the model described in its own words wins over the draw. No model is needed.

Nothing here holds a person, place, album or asset: the theme and reasons come from kinds and
the season, and a style the text model described in its own words is sent to the generator but
left out of the evidence.
"""

from __future__ import annotations

import json
import random
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from immich_memories.audio.film_mood import (
    FilmFacts,
    facts_for_render,
    read_plan,
    style_gate_for,
)
from immich_memories.audio.generators.ace_step_captions import (
    MOOD_PROFILES,
    MOOD_STYLE_TESTS,
)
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
# A film with no motion and no sound stays short of loud, whatever the model says.
_STILL_MOTION = 0.1
_STILL_MUSIC = 0.2
# A genre the listening tests never rated weighs as one kept half the time.
_UNRATED = 0.5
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
# Without a model, a film full of its own music leans this far towards a band.
_LIVE_LEAN = {"rock": 5.0}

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
            share * leaning.get(name, 1.0) * max(GENRES[key].often for key, _ in inside[name])
            for name, share in zip(ranked, shares, strict=True)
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
    energy = MOOD_PROFILES[mood].energy
    level = "low" if energy < 0.34 else "high" if energy > 0.7 else "medium"
    if detail is not None:
        level = detail.energy_level
    still = (
        facts.shots
        and facts.share(facts.moving) < _STILL_MOTION
        and facts.share(facts.with_music) < _STILL_MUSIC
    )
    return "medium" if still and level == "high" else level


def _weight(key: str, folder: str, season: str | None, recent: Sequence[str]) -> float:
    row = GENRES[key]
    kept, rated = MOOD_STYLE_TESTS.get(folder, {}).get(key, (0, 0))
    kept, rated = kept + row.heard[0], rated + row.heard[1]
    weight = (kept + 1) / (rated + 2) if rated else _UNRATED
    if key in _SEASONAL.get(season or "", ()):
        weight *= _IN_SEASON
    return weight * _HEARD_LATELY if key in recent else weight


def _playable(level: str, gate: StyleGate, folder: str) -> list[str]:
    """The genres whose energy the film has and whose gate it earned."""
    return [key for key, row in GENRES.items() if level in row.energy and earned(key, gate, folder)]


def _live(facts: FilmFacts, level: str) -> bool:
    return level != "low" and facts.share(facts.with_music) >= _LIVE_MUSIC_SHARE


def _of_the_kind(facts: FilmFacts, level: str, playable: list[str]) -> list[str]:
    """Those the kind of film calls for, or all of them when none does."""
    kind = "live" if _live(facts, level) else _kind(facts)[0]
    return [key for key in playable if kind in GENRES[key].films] or playable


def _family_weights(
    facts: FilmFacts, level: str, narrowed: bool, recent: Sequence[str]
) -> tuple[tuple[str, float], ...]:
    weights = _LIVE_LEAN.copy() if _live(facts, level) and not narrowed else {}
    for family in {GENRES[key].family for key in recent if key in GENRES}:
        weights[family] = weights.get(family, 1.0) * _FAMILY_HEARD_LATELY
    return tuple(sorted(weights.items()))


def brief_for(
    facts: FilmFacts,
    mood: str,
    *,
    detail: VideoMood | None = None,
    gate: StyleGate | None = None,
    recent: Sequence[str] = (),
) -> BriefChoices:
    """What a film of these facts and this music mood may be asked to play.

    ``detail`` is the text model's judgment when one answered; ``gate`` defaults to what the
    facts earn; ``recent`` are the genres the last films played.
    """
    level, folder = _level(facts, mood, detail), MOOD_FOLDERS.get(mood, mood)
    # The moods of one folder earn the same genres here: "exciting" is as energetic as "energetic".
    gate = style_gate_for(facts, folder) if gate is None else gate
    playable = _playable(level, gate, folder)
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
        weights=tuple((key, _weight(key, folder, facts.season, recent)) for key in fitting),
        model_families=families,
        narrowed=bool(named),
        family_weights=_family_weights(facts, level, bool(named), recent),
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
    clips: Sequence[Any],
    attempt: Path | None,
    *,
    memory_type: str | None,
    mood: str,
    detail: VideoMood | None = None,
    hemisphere: str = "north",
) -> BriefChoices:
    """The choices for the film about to be scored."""
    facts = facts_for_render(
        clips, read_plan(attempt), memory_type=memory_type, hemisphere=hemisphere
    )
    return brief_for(facts, mood, detail=detail, recent=_recent_genres(attempt))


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
