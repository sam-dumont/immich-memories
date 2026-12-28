"""What looks at a film's videos for somebody who walks through them: the outline model and the face
detector, both on the processor."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import cv2
import numpy as np

from immich_memories.analysis.clips.walk_readings import People

if TYPE_CHECKING:
    from immich_memories.photos.body_model import BodyModel
    from immich_memories.photos.face_detector import FaceDetector, SeenFace

__all__ = ["WalkEyes"]

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class WalkEyes:
    bodies: BodyModel
    detector: FaceDetector

    @property
    def key(self) -> str:
        return f"{self.bodies.key}|yunet-2023mar"

    def people(self, picture: np.ndarray) -> People:
        return self.bodies.seen(cv2.cvtColor(picture, cv2.COLOR_RGB2BGR))

    def faces(self, picture: np.ndarray) -> Sequence[SeenFace]:
        return self.detector.faces(cv2.cvtColor(picture, cv2.COLOR_RGB2BGR))

    @classmethod
    def open(cls, model: Path) -> WalkEyes | None:
        """None without them, and the log says why; the film cuts there as it always did."""
        from immich_memories.photos.body_model import BodyModel
        from immich_memories.photos.face_detector import FaceDetector

        try:
            return cls(BodyModel.open(model), FaceDetector())
        except FileNotFoundError:
            logger.info(
                "Nobody walks on into another video: the outline model isn't installed"
                " (`models fetch` gets it)"
            )
        except Exception as exc:  # noqa: BLE001 - a film never fails for an effect it can do without
            logger.warning(
                "Nobody walks on into another video: the models can't be used (%s)",
                type(exc).__name__,
            )
        return None
