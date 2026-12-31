"""A film's music mood from facts the run already has, with no model (#2471).

How lively the film's own pictures look sets the mood: the same reading that sets how long its
photos stay (`triage.liveliness`), averaged over its shots. The mood is the one whose energy is
nearest. A birthday, a holiday or a trip starts halfway to full swing, so its music is never calm.
A film nobody could read gets the middle.

The other facts (the kind of film, its season, its own music, its company) say what the song is
about and which loud genres it has earned.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from immich_memories.audio.generators.ace_step_captions import MOOD_PROFILES
from immich_memories.audio.mood_analyzer import MOOD_FOLDERS, VideoMood
from immich_memories.audio.style_gate import StyleGate

# The moods a film can read as, quiet to lively.
_LADDER = ("calm", "peaceful", "tender", "playful", "happy", "exciting", "energetic")
# Stories that set the tone once the planner weighed them as the heart of the film.
_CENTRAL_WEIGHTS = frozenset({"dominant", "major"})
_MOTION_KINDS = frozenset({"video", "live-motion", "motion"})
_OCCASIONS = ("birthday", "holiday", "trip")
# This share of the shots with music or a group in them makes a lively film a party.
_COMPANY = 0.3
# A film nobody could read is neither quiet nor lively.
_UNKNOWN = 0.5
GROUP_FACES = 3
_TEMPO = {"low": "slow", "medium": "medium", "high": "fast"}
_SEASONS = {
    12: "winter",
    1: "winter",
    2: "winter",
    3: "spring",
    4: "spring",
    5: "spring",
    6: "summer",
    7: "summer",
    8: "summer",
    9: "autumn",
    10: "autumn",
    11: "autumn",
}


@dataclass(frozen=True)
class FilmFacts:
    """What the film is, as counts and kinds: no names, places or ids."""

    memory_type: str | None = None
    # Occasions of the stories weighed dominant or major: birthday, visit, trip, leg, event.
    occasions: tuple[str, ...] = ()
    shots: int = 0
    moving: int = 0
    with_music: int = 0
    crowded: int = 0
    month: int | None = None
    hemisphere: str = "north"
    # How lively its shots look, from 0 (still) to 1 (in full swing); None when nobody could say.
    liveliness: float | None = None

    @property
    def season(self) -> str | None:
        if self.month is None:
            return None
        month = self.month
        if self.hemisphere.lower() == "south":
            month = (month + 5) % 12 + 1
        return _SEASONS[month]

    def share(self, count: int) -> float:
        return count / self.shots if self.shots else 0.0


@dataclass(frozen=True)
class RulesMood:
    """The mood the facts gave, and the facts that gave it, in words."""

    mood: VideoMood
    reasons: tuple[str, ...]


def read_plan(attempt: Path | None) -> dict[str, Any] | None:
    """The attempt's saved plan, or None when it left none behind."""
    if attempt is None:
        return None
    path = Path(attempt) / "plan.private.json"
    try:
        plan = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return plan if isinstance(plan, dict) else None


def facts_from_plan(
    plan: Mapping[str, Any] | None,
    *,
    memory_type: str | None = None,
    hemisphere: str = "north",
    liveliness: float | None = None,
) -> FilmFacts:
    """Facts from the saved plan alone: its memory type, weighed stories and carriers."""
    plan = plan or {}
    carriers = [row for row in plan.get("carriers") or () if isinstance(row, Mapping)]
    return FilmFacts(
        memory_type=memory_type or _plan_memory_type(plan),
        occasions=_central_occasions(plan),
        shots=len(carriers),
        moving=sum(str(row.get("kind") or "") in _MOTION_KINDS for row in carriers),
        with_music=sum(bool(row.get("has_music")) for row in carriers),
        month=_common_month(str(row.get("taken") or "") for row in carriers),
        hemisphere=hemisphere,
        liveliness=liveliness,
    )


def facts_for_render(
    clips: Iterable[Any],
    plan: Mapping[str, Any] | None,
    *,
    memory_type: str | None,
    hemisphere: str = "north",
    liveliness: float | None = None,
) -> FilmFacts:
    """Facts for the film being rendered: its clips, plus the plan's weighed stories."""
    shots = [clip for clip in clips if not getattr(clip, "is_title_screen", False)]
    planned = facts_from_plan(
        plan, memory_type=memory_type, hemisphere=hemisphere, liveliness=liveliness
    )
    if not shots:
        return planned
    return FilmFacts(
        memory_type=planned.memory_type,
        occasions=planned.occasions,
        shots=len(shots),
        moving=sum(not clip.is_photo for clip in shots),
        with_music=sum(bool(clip.has_music) for clip in shots),
        crowded=sum(len(clip.known_faces.faces) >= GROUP_FACES for clip in shots),
        month=_common_month(str(clip.date or "") for clip in shots) or planned.month,
        hemisphere=hemisphere,
        liveliness=liveliness,
    )


def _plan_memory_type(plan: Mapping[str, Any]) -> str | None:
    policy = (plan.get("render_timing") or {}).get("policy") or {}
    value = policy.get("memory_type") if isinstance(policy, Mapping) else None
    return value if isinstance(value, str) and value else None


def _central_occasions(plan: Mapping[str, Any]) -> tuple[str, ...]:
    occasions: list[str] = []
    for story in (plan.get("story") or {}).get("episodes") or ():
        if not isinstance(story, Mapping) or story.get("weight") not in _CENTRAL_WEIGHTS:
            continue
        occasion = story.get("occasion") or ("trip" if story.get("kind") == "trip" else None)
        if isinstance(occasion, str) and occasion not in occasions:
            occasions.append(occasion)
    return tuple(occasions)


def _common_month(dates: Iterable[str]) -> int | None:
    months = Counter(date[5:7] for date in dates if len(date) >= 7 and date[5:7].isdigit())
    if not months:
        return None
    month = int(months.most_common(1)[0][0])
    return month if 1 <= month <= 12 else None


def level_of(energy: float) -> str:
    """The energy level a mood or a reading this lively has."""
    return "low" if energy < 0.34 else "high" if energy > 0.7 else "medium"


def rules_mood(facts: FilmFacts) -> RulesMood:
    """The mood nearest to how lively the film's pictures look."""
    energy, reasons = _UNKNOWN, ["nobody could say how lively its pictures look"]
    if facts.liveliness is not None:
        energy, reasons = facts.liveliness, [_looks_line(facts.liveliness)]
    kinds = {facts.memory_type, "birthday" if "birthday" in facts.occasions else None}
    if occasion := next((name for name in _OCCASIONS if name in kinds), None):
        energy = (energy + 1) / 2
        reasons.append(f"a {occasion}")
    mood = min(_LADDER, key=lambda name: abs(MOOD_PROFILES[name].energy - energy))
    return RulesMood(_video_mood(mood), tuple(reasons))


def style_gate_for(facts: FilmFacts, mood: str | None, refused: Iterable[str] = ()) -> StyleGate:
    """What the film earns: post-rock and drum and bass for action, funk for a party.

    Both need an energetic mood. Action also needs pictures that look as lively as one, so a film
    nobody could read hasn't earned it. A party needs company, music in its shots' own sound or
    groups of three or more, and pictures that don't look still. ``refused`` are the genres this
    owner never wants, whatever the film earns.
    """
    refused = tuple(refused)
    if MOOD_FOLDERS.get(mood or "", mood) != "energetic":
        return StyleGate(refused=refused)
    looks = level_of(_UNKNOWN if facts.liveliness is None else facts.liveliness)
    company = max(facts.share(facts.with_music), facts.share(facts.crowded))
    return StyleGate(looks == "high", looks != "low" and company >= _COMPANY, refused)


def _video_mood(mood: str) -> VideoMood:
    level = level_of(MOOD_PROFILES[mood].energy)
    return VideoMood(primary_mood=mood, energy_level=level, tempo_suggestion=_TEMPO[level])


def _looks_line(liveliness: float) -> str:
    return f"its pictures look {round(liveliness * 100)} % lively"


def fact_lines(facts: FilmFacts) -> list[str]:
    """The facts as prompt lines for the text model, the same ones the rules read."""
    lines: list[str] = []
    if facts.memory_type:
        lines.append(f"Memory type: {facts.memory_type.replace('_', ' ')}")
    if facts.occasions:
        lines.append(f"Main stories: {', '.join(facts.occasions)}")
    if facts.season:
        lines.append(f"Season: {facts.season}")
    if facts.liveliness is not None:
        lines.append(
            f"How lively its pictures look: {round(facts.liveliness * 100)} of 100 "
            "(0 is still, 100 is in full swing)"
        )
    if facts.shots:
        lines.extend(
            (
                f"Motion: {facts.moving} of {facts.shots} shots move (videos, Live Photos)",
                f"Music in the shots' own sound: {facts.with_music} of {facts.shots}",
            )
        )
        if facts.crowded:
            lines.append(f"Groups of three or more people: {facts.crowded} of {facts.shots}")
    return lines
