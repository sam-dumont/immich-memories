"""What one music take asks of a generator: its caption, key, seed and length.

Shared by the ACE-Step and Flash backends, so a film's take reads the same whichever model
makes it.
"""

from __future__ import annotations

import random

from immich_memories.audio.generators.ace_step_captions import build_ace_caption_structured
from immich_memories.audio.generators.base import GenerationRequest


def detect_season(mood: str) -> str | None:
    """Detect season from mood keywords."""
    mood_lower = mood.lower()
    if "holiday" in mood_lower or "festive" in mood_lower:
        return "holiday"
    if "winter" in mood_lower:
        return "winter"
    if "summer" in mood_lower or "sunny" in mood_lower:
        return "summer"
    if "spring" in mood_lower or "fresh" in mood_lower:
        return "spring"
    if "autumn" in mood_lower or "fall" in mood_lower or "cozy" in mood_lower:
        return "autumn"
    return None


# Seconds of work allowed per second of music, on top of the configured timeout. The slowest
# card Flash was run on takes about 12.
_WORK_PER_SECOND = 30


def take_timeout(configured: float, duration: float) -> float:
    """How long a take may run: the configured timeout, plus time for the length asked."""
    return configured + _WORK_PER_SECOND * duration


def mood_to_structured_prompt(
    mood: str,
    scene_moods: list[str] | None = None,
    cadence_seconds: float | None = None,
    mood_detail=None,
    rng: random.Random | None = None,
    gate=None,
):
    """Convert mood to structured ACE-Step caption with explicit musical params.

    Returns ACECaptionResult with caption, lyrics, bpm, key_scale, time_signature.
    """
    return build_ace_caption_structured(
        mood,
        season=detect_season(mood),
        cadence_seconds=cadence_seconds,
        scene_moods=scene_moods,
        mood_detail=mood_detail,
        rng=rng,
        gate=gate,
    )


def caption_for(request: GenerationRequest):
    """The structured caption for this request, the same for every take of one film."""
    scene_moods = None
    if request.is_multi_scene:
        scene_moods = [s.get("mood", "upbeat") for s in request.scenes]
    # WHY: a seeded draw is the film's style choice, not a security token.
    rng = random.Random(request.seed) if request.seed is not None else None  # noqa: S311
    return mood_to_structured_prompt(
        scene_moods[0] if scene_moods else request.prompt,
        scene_moods=scene_moods,
        cadence_seconds=request.photo_cadence_seconds,
        mood_detail=request.mood_detail,
        rng=rng,
        gate=request.style_gate,
    )


def take_seed(request: GenerationRequest) -> int | None:
    """This take's diffusion seed: the film's seed, stepped per take."""
    if request.seed is None:
        return None
    return (request.seed + request.variation_index) % (2**31)


def pinned_key_and_meter(request: GenerationRequest, caption) -> tuple[str, str]:
    """Key and meter to send ACE-Step on every take, single or joined.

    Left empty, the key reaches the DiT as the literal "keyscale: N/A" when the planner is
    off (our default), so "leave it to the model" does not hold: in listening tests a pinned
    key and 4/4 beat an empty pair in every style. Joined takes also need them to agree, or
    each take picks its own and every seam changes key (#2472).
    """
    return caption.key_scale, caption.time_signature


def take_duration(request: GenerationRequest) -> float:
    """Keep legacy scene timing, within an optional per-take bound."""
    duration = (
        sum(scene.get("duration", 30) for scene in request.scenes)
        if request.is_multi_scene
        else request.duration_seconds
    )
    if request.duration_limit_seconds is not None:
        duration = min(duration, request.duration_limit_seconds)
    return float(duration)
