"""What looks at a film's photos for the people on them: the outline model, on the processor."""

from __future__ import annotations

import logging
from functools import partial
from pathlib import Path

import cv2
import numpy as np

from immich_memories.analysis.dynamic.finds import Box
from immich_memories.analysis.dynamic.opening_finder import OpenedPhoto

__all__ = ["opened_photo"]

logger = logging.getLogger(__name__)

# Surer than this, the model means somebody.
_SOMEBODY = 0.25


def opened_photo(preview: bytes, model: Path) -> OpenedPhoto | None:
    """The photo behind these bytes, or None when they can't be read."""
    picture = cv2.imdecode(np.frombuffer(preview, np.uint8), cv2.IMREAD_COLOR)
    return None if picture is None else OpenedPhoto(picture, partial(_people_on, picture, model))


def _people_on(picture: np.ndarray, model: Path) -> tuple[Box, ...] | None:
    """Everybody the model sees, or None without it: the film cuts there as it always did."""
    from immich_memories.photos.body_model import BodyModel

    try:
        scores, boxes, _ = BodyModel.open(model).seen(picture)
    except FileNotFoundError:
        logger.info(
            "Nobody can say who is in an opening: the outline model isn't installed"
            " (`models fetch` gets it)"
        )
        return None
    except Exception as exc:  # noqa: BLE001 - a film never fails for an effect it can do without
        logger.warning(
            "Nobody can say who is in an opening: the model can't be used (%s)", type(exc).__name__
        )
        return None
    return tuple(
        (float(x - w / 2), float(y - h / 2), float(x + w / 2), float(y + h / 2))
        for x, y, w, h in boxes[scores >= _SOMEBODY]
    )
