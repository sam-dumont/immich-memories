"""One Flash take whose score is rearranged for the film before it is played (#3134).

Flash writes its score (a run without music), `score_shape` rearranges it here, and a second run
plays the result. This always happens in the app, whether its runs go to the worker on this host or
to a Flash service. Whatever goes wrong, the film gets Flash's own song, except after a timeout:
Flash hangs then, and this take ends as a plain one that timed out would.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import asdict
from typing import Any

from immich_memories.audio.abc_score import parse_score
from immich_memories.audio.generators.base import GenerationTimeout
from immich_memories.audio.score_shape import FilmShape, Shaped, shape_for_film

logger = logging.getLogger(__name__)

# One run of Flash, here or on another host: what is asked in, its answer out.
Run = Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]


_PLAIN = "The song is not shaped to the film and plays through: %s"


async def _tried(run: Run, payload: dict[str, Any]) -> dict[str, Any] | None:
    try:
        return await run(payload)
    except GenerationTimeout:
        logger.warning(
            "Flash timed out on the song shaped to the film; this take is not tried again"
        )
        raise
    except Exception as error:
        # WHY broad: a plain take is still to come, and it raises if Flash really cannot play.
        logger.warning("Flash could not follow the score (%s)", type(error).__name__)
        return None


def _record(shape: FilmShape, shaped: Shaped | None, reason: str) -> dict[str, Any]:
    return {
        **{
            name: round(value, 2) if isinstance(value, int | float) else value
            for name, value in asdict(shape).items()
        },
        "plan": [[part.role, part.bars] for part in shaped.plan] if shaped else [],
        "reason": reason,
        "ending_from": None if reason or not shaped else _ending_from(shaped, shape.film_seconds),
    }


def _ending_from(shaped: Shaped, film_seconds: float) -> float:
    """The second a song that follows its plan is still playing at: the last bar before its
    outro. The plan's bars fill the film."""
    bars = sum(part.bars for part in shaped.plan)
    outro = sum(part.bars for part in shaped.plan if part.role == "outro")
    return round(film_seconds * (bars - outro - 1) / bars, 2)


async def make_take(run: Run, payload: dict[str, Any], shape: FilmShape | None) -> dict[str, Any]:
    """The take for ``payload``, its song shaped to the film when the film asks for it."""
    # A take shorter than the film loops, so a plan of the whole film would not land.
    if shape is None or payload["duration"] < shape.film_seconds:
        return await run(payload)
    first = await _tried(run, payload | {"score_only": True})
    if not first or not first.get("abc"):
        reason = "Flash wrote no score to shape"
        logger.warning(_PLAIN, reason)
        return await run(payload) | {"shape": _record(shape, None, reason)}
    own = str(first["abc"])
    shaped = shape_for_film(own, shape)
    reason = shaped.reason
    for score in dict.fromkeys((shaped.score, own)):
        # The score's own tempo: beside another one, Flash plays a different song.
        read = parse_score(score)
        bpm = round(read.bpm) if read else first["bpm"]
        # Flash may write a beat or two outside the genre's band.
        band = sorted((*payload["bpm_band"], bpm))
        ask = {"bpm": bpm, "bpm_band": [band[0], band[-1]], "score": score}
        data = await _tried(run, payload | ask)
        if data:
            break
        reason = reason or "Flash could not play the shaped score"
    else:
        data, score = await run(payload), ""
    if reason:
        logger.warning(_PLAIN, reason)
    else:
        logger.info("The song is shaped to the film")
    return data | {
        "planned_bpm": first["planned_bpm"],
        "abc": score or data.get("abc", ""),
        "own_abc": own,
        "shape": _record(shape, shaped, reason),
    }
