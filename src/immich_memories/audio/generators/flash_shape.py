"""One Flash take whose score is rearranged for the film before it is played (#3134).

Flash writes its score (a worker run without music), `score_shape` rearranges it here, and a
second run plays the result. Both Flash routes use this: the local backend and the service.
Whatever goes wrong, the film gets Flash's own song.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import asdict
from typing import Any

from immich_memories.audio.score_shape import FilmShape, Shaped, shape_for_film

logger = logging.getLogger(__name__)

# One run of the Flash worker: the payload in, its answer out.
Run = Callable[[dict[str, Any]], dict[str, Any]]


def _tried(run: Run, payload: dict[str, Any]) -> dict[str, Any] | None:
    try:
        return run(payload)
    except Exception as error:
        # WHY broad: a plain take is still to come, and it raises if Flash really cannot play.
        logger.warning("Flash could not follow the score (%s)", type(error).__name__)
        return None


def _record(shape: FilmShape, shaped: Shaped | None, reason: str) -> dict[str, Any]:
    return {
        **{name: round(value, 2) for name, value in asdict(shape).items()},
        "plan": [[part.role, part.bars] for part in shaped.plan] if shaped else [],
        "reason": reason,
    }


def make_take(run: Run, payload: dict[str, Any], shape: FilmShape | None) -> dict[str, Any]:
    """The take for ``payload``, its song shaped to the film when the film asks for it."""
    # A take shorter than the film loops, so a plan of the whole film would not land.
    if shape is None or payload["duration"] < shape.film_seconds:
        return run(payload)
    first = _tried(run, payload | {"score_only": True})
    if not first or not first.get("abc"):
        return run(payload) | {"shape": _record(shape, None, "Flash wrote no score to shape")}
    own = str(first["abc"])
    shaped = shape_for_film(own, shape)
    reason = shaped.reason
    for score in dict.fromkeys((shaped.score, own)):
        data = _tried(run, payload | {"bpm": first["bpm"], "score": score})
        if data:
            break
        reason = reason or "Flash could not play the shaped score"
    else:
        data, score = run(payload), ""
    logger.info("Flash song shaped to the film: %s", reason or "yes")
    return data | {
        "planned_bpm": first["planned_bpm"],
        "abc": score or data.get("abc", ""),
        "own_abc": own,
        "shape": _record(shape, shaped, reason),
    }
