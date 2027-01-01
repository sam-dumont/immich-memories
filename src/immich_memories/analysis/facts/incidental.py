"""Empty work spaces and object records in an automatically chosen film."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator, Mapping

import cv2
import numpy as np

from immich_memories.analysis.facts.standing_facts import names_someone_alive
from immich_memories.api.models import AssetType


def _isolated_item(preview: bytes | None) -> bool:
    """A distinct subject fills the middle against one continuous background."""
    if not preview:
        return False
    try:
        image = cv2.imdecode(np.frombuffer(preview, np.uint8), cv2.IMREAD_REDUCED_COLOR_2)
    except cv2.error:
        return False
    if image is None or min(image.shape[:2]) < 48:
        return False
    small = cv2.resize(image, (144, 144), interpolation=cv2.INTER_AREA)
    lab = cv2.cvtColor(small, cv2.COLOR_BGR2LAB).astype(np.float32)
    # Give changes of illumination across a table less weight than colour changes.
    lab[:, :, 0] *= 0.25
    rim = np.ones(lab.shape[:2], dtype=bool)
    rim[18:-18, 18:-18] = False
    backdrop = np.median(lab[rim], axis=0)
    subject = np.linalg.norm(lab - backdrop, axis=2) > 24
    return bool(subject[rim].mean() < 1 / 6 and subject[36:-36, 36:-36].mean() >= 2 / 3)


def _unoccupied(source, key: str, heads: Mapping[str, str]) -> bool:
    asset = source.assets.get(key)
    if not asset or asset.type != AssetType.IMAGE or asset.people or asset.faces:
        return False
    if heads.get("people") != "none" or heads.get("activity") not in {"other", "posing", "working"}:
        return False
    description = source.audience_annotations[key].description
    return not description or not names_someone_alive(description)


def _kind(heads: Mapping[str, str]) -> str | None:
    frame = heads.get("frame_kind")
    if frame == "meaningful_record":
        return "record"
    if heads.get("location") != "indoor":
        return None
    if frame == "empty_room_ceiling_or_floor":
        return "empty"
    if heads.get("activity") != "working":
        return None
    if frame == "place_or_scenery":
        return "room"
    if frame == "lone_everyday_object":
        return "private" if heads.get("venue") == "private_facility" else "object"
    return None


def _supported(source, members) -> set[str]:
    # One view of an interior is often the place the film is about. Look for an
    # independent reading of an empty room or another work view in the same burst.
    votes: Counter[str] = Counter()
    for key in set(members):
        asset = source.assets.get(key)
        if asset and (asset.people or asset.faces):
            return set()
        record = source.audience_annotations.get(key)
        if not record:
            continue
        heads = dict(record.heads)
        if heads.get("people") in {"one", "two", "small-group", "crowd"}:
            return set()
        kind = _kind(heads)
        if kind and _unoccupied(source, key, heads):
            votes[kind] += 1
    supported = {"record", *(kind for kind in ("private", "object") if votes[kind] >= 2)}
    if votes["room"] >= 3 or votes["empty"] and votes["room"]:
        supported.update({"room", "empty"})
    return supported


def _candidates(source, heads_of: Mapping[str, Mapping[str, str]]) -> dict[str, str]:
    candidates: dict[str, str] = {}
    for key, heads in heads_of.items():
        kind = _kind(heads)
        if (
            not kind
            or key in source.owner_required_asset_ids
            or not _unoccupied(source, key, heads)
        ):
            continue
        # A star wins unless two separate frames agree on a private utility shot.
        if source.assets[key].is_favorite and kind != "private":
            continue
        candidates[key] = kind
    return candidates


def incidental_pictures(source, ports, heads_of: Mapping[str, Mapping[str, str]]) -> Iterator[str]:
    """Keep automatic filler out of the picture pool, including later refills and partners."""
    if not heads_of or source.intent.pool_is_subject or source.case.from_album:
        return
    candidates = _candidates(source, heads_of)
    if not candidates:
        return
    preview = getattr(ports, "cached_preview", None)
    for members in source.moment_asset_ids.values():
        matched = candidates.keys() & members
        if not matched:
            continue
        supported = _supported(source, members)
        for key in matched:
            kind = candidates[key]
            if kind in supported and (kind != "record" or preview and _isolated_item(preview(key))):
                yield key
