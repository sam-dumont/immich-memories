"""What `runs why` says about a picture that was looked at to support a group."""

from __future__ import annotations

import json
from contextlib import suppress
from pathlib import Path
from typing import Any

from immich_memories.analysis.dynamic.saved import read_dynamic_plan
from immich_memories.analysis.structure.extra_picture_rules import REFUSALS
from immich_memories.analysis.structure.extra_pictures import GROUP_MATERIAL
from immich_memories.analysis.structure.group_material import GroupMaterial
from immich_memories.operations.storyboard import PLAN_FILE

_FOR = {
    "moment": "more of the moment of a shot in the film",
    "period": "more of the time around a shot in the film",
}
_PREPARE = "; prepare its month again: immich-memories prepare --year YYYY --month M"


def extra_picture_note(attempt_dir: Path | None, asset_id: str) -> str:
    """Whether the film's groups could use this picture and what for, or why they could not;
    nothing for a picture nobody asked about."""
    found = _found(attempt_dir)
    row = next((r for r in found.get("extras", ()) if r["asset_id"] == asset_id), None)
    if attempt_dir is None or not found:
        return ""
    if row is not None:
        about = f": {_FOR[row['purpose']]}" + (f", {row['who']}" if row["who"] else "")
        if _in_a_group(attempt_dir, asset_id):
            return f"  shown in a group{about}"
        return f"  could support a group{about}; no group of this film uses it"
    reason = GroupMaterial.from_record(found).why_not(asset_id)
    if reason is None or reason == "unknown":
        return ""
    words = REFUSALS.get(reason, reason) + (_PREPARE if reason == "facts" else "")
    return f"  not shown in a group: {words}"


def _found(attempt_dir: Path | None) -> dict[str, Any]:
    with suppress(OSError, ValueError):
        if attempt_dir is not None:
            return json.loads((Path(attempt_dir) / PLAN_FILE).read_text()).get(GROUP_MATERIAL, {})
    return {}


def _in_a_group(attempt_dir: Path, asset_id: str) -> bool:
    with suppress(OSError, ValueError):
        plan = read_dynamic_plan(attempt_dir)
        return plan is not None and any(asset_id in unit.extra for unit in plan.units)
    return False
