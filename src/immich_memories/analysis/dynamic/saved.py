"""The dynamic plan in the run folder: written beside the cut's plan, read back by a render."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from immich_memories.analysis.dynamic.units import DynamicPlan, plan_from, plan_record
from immich_memories.security import write_secret_file

if TYPE_CHECKING:
    from immich_memories.analysis.dynamic.cut import SettledCut
    from immich_memories.analysis.dynamic.step import DynamicStep

__all__ = ["DYNAMIC_PLAN_FILE", "keep_dynamic_plan", "read_dynamic_plan"]

logger = logging.getLogger(__name__)

DYNAMIC_PLAN_FILE = "dynamic-plan.private.json"


def keep_dynamic_plan(
    step: Callable[[], DynamicStep | None],
    cut: Callable[[], SettledCut],
    attempt_dir: Path,
    photo_seconds: float | None = None,
    *,
    released_seconds: float = 0.0,
) -> DynamicPlan | None:
    """Plan the settled cut's effects and keep them for its render; a failure leaves no plan.

    Both come as calls, so that nothing on the way to a plan can fail the film.
    """
    try:
        made = step()
        if made is None:
            return None
        plan = replace(made.plan(cut()), photo_seconds=photo_seconds)
        # The automatic cut got shorter once we knew its shots. The units were
        # fitted with that unused time available, so keep it for the render.
        plan = replace(plan, may_grow=plan.may_grow + released_seconds)
        record = json.dumps(plan_record(plan), indent=2)
        write_secret_file(Path(attempt_dir) / DYNAMIC_PLAN_FILE, record)
        return plan
    except Exception:  # WHY: a cut without a dynamic plan renders its shots plainly
        logger.warning("The film's effects could not be planned; it is made without them")
        logger.debug("Dynamic plan not kept", exc_info=True)
        return None


def read_dynamic_plan(attempt_dir: Path) -> DynamicPlan | None:
    """The cut's dynamic plan, or None for a cut that has none.

    Raises `OSError` or `ValueError` for a file that is there and can't be trusted.
    """
    path = Path(attempt_dir) / DYNAMIC_PLAN_FILE
    if not path.is_file():
        return None
    return plan_from(json.loads(path.read_text()))
