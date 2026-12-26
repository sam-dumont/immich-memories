"""Whether a picture came from a camera this household uses, or from somebody else's.

Nobody lists their cameras. The library knows: a household's camera took pictures on many
different days. Counting pictures would not do, since a photographer at an event delivers a
hundred of one morning. A picture that names no camera was sent by somebody or exported by a tool.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from immich_memories.tracks import rules

logger = logging.getLogger(__name__)

# How many different days a camera was used on; it may stop counting at the second argument.
DaysUsed = Callable[[str, int], int]


class HouseholdCameras:
    """Asks the library once per camera. When it can't say, a camera counts as the household's."""

    def __init__(self, days_used: DaysUsed | None = None) -> None:
        self._days_used = days_used
        self._foreign: dict[str, bool] = {}

    def is_foreign(self, camera: str | None) -> bool:
        """Whether this camera (None: the picture names none) is somebody else's."""
        if camera is None:
            return True
        if camera not in self._foreign:
            self._foreign[camera] = self._ask(camera)
        return self._foreign[camera]

    def _ask(self, camera: str) -> bool:
        if self._days_used is None:
            return False
        enough = rules.HOUSEHOLD_CAMERA_DAYS
        try:
            return self._days_used(camera, enough) < enough
        # WHY: this only adds evidence. Without an answer nobody is taken for a photographer.
        except Exception as error:  # noqa: BLE001
            logger.warning("Cameras were not looked up: %s", type(error).__name__)
            self._days_used = None
            return False
