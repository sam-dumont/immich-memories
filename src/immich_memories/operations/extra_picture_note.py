"""What `runs why` says about a picture that was looked at to support a group."""

from __future__ import annotations

import json
from contextlib import suppress
from pathlib import Path
from typing import Any

from immich_memories.analysis.dynamic.group_places import SPARE
from immich_memories.analysis.structure.extra_picture_rules import REFUSALS
from immich_memories.analysis.structure.extra_pictures import GROUP_MATERIAL
from immich_memories.analysis.structure.group_material import GroupMaterial
from immich_memories.operations.groups_in_cut import effects_in_cut
from immich_memories.operations.storyboard import PLAN_FILE
from immich_memories.processing.face_run import FACE_RUN
from immich_memories.processing.group_grids import KINDS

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
    # A run of faces can show a photo that was too like another for a wall.
    about = ""
    if row is not None:
        about = f": {_FOR[row['purpose']]}" + (f", {row['who']}" if row["who"] else "")
    if role := _group_role(attempt_dir, asset_id):
        return f"  {role}{about}"
    if row is not None:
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


def _group_role(attempt_dir: Path, asset_id: str) -> str:
    plan = effects_in_cut(attempt_dir)
    if plan is None:
        return ""
    for unit in plan.units:
        for picture in unit.pictures:
            if picture.role == "chosen" or picture.asset_id != asset_id:
                continue
            role = "kept as a spare" if picture.options.get(SPARE) else "shown in a group"
            if unit.effect and unit.effect in (*KINDS, FACE_RUN):
                return f"{role} ({unit.effect.replace('_', ' ')})"
            return role
    return ""
