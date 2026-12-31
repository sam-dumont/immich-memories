"""The files of the extra pictures a film's groups and maps show, asked for when it is drawn.

`picture_files` is the one way a drawer gets a picture the cut doesn't have. The film's plan
already vetted it (`GroupMaterial.picture`); a render may come months later, so this asks again
whether the owner ruled it out since, and whether Immich still has it on the timeline. What
comes back is the picture as Immich gives it, its edit when it has one, downloaded once per run
to the folder photos are rendered from. A picture that isn't in the answer is not available:
the unit shows its others, or its shots play plainly. Nothing here fails a film.
"""

from __future__ import annotations

import json
import logging
from collections import Counter
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from immich_memories.analysis.audience.shareability import load_flags, never_auto_ids
from immich_memories.analysis.corpus.name_filter import not_on_the_timeline
from immich_memories.analysis.structure.extra_pictures import GROUP_MATERIAL
from immich_memories.analysis.structure.group_material import GroupMaterial
from immich_memories.api.immich import ImmichNotFoundError
from immich_memories.api.models import Asset
from immich_memories.db import opened_store
from immich_memories.operations.storyboard import PLAN_FILE
from immich_memories.photos.photo_pipeline import download_photo, source_photo_path

if TYPE_CHECKING:
    from immich_memories.generate import GenerationParams

__all__ = ["PictureFile", "picture_files", "pictures_let_through"]

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class PictureFile:
    """A picture that may be shown: what Immich says of it now, and its file, still to be
    decoded and turned upright (`photos.animator.prepare_photo_source`)."""

    asset: Asset
    path: Path


class _NotAvailable(Exception):
    """Why one picture can't be shown, in words for the log."""


def picture_files(
    params: GenerationParams, asset_ids: Iterable[str], directory: Path
) -> dict[str, PictureFile]:
    """The file of each of these pictures that may be shown and could be read, by asset id."""
    wanted = list(dict.fromkeys(asset_ids))
    if not wanted:
        return {}
    files: dict[str, PictureFile] = {}
    lost: Counter[str] = Counter()
    try:
        refused = _refused(params, wanted)
        folder = directory / "photos"
        folder.mkdir(parents=True, exist_ok=True)
    except Exception:  # WHY: what can't be checked isn't shown, and the film goes on without
        logger.debug("The extra pictures could not be checked", exc_info=True)
        lost["they could not be checked"] = len(wanted)
        wanted = []
    for asset_id in wanted:
        try:
            files[asset_id] = _file(params, asset_id, refused.get(asset_id), folder)
        except _NotAvailable as why:
            lost[str(why)] += 1
        except Exception:  # WHY: one picture costs its place in a group, never the film
            logger.debug("An extra picture could not be read", exc_info=True)
            lost["Immich could not give them"] += 1
    if lost:
        logger.warning(
            "%d extra pictures are left out of the film's effects: %s",
            lost.total(),
            "; ".join(f"{why} ({count})" for why, count in sorted(lost.items())),
        )
    return files


def pictures_let_through(params: GenerationParams, asset_ids: Iterable[str]) -> frozenset[str]:
    """Which of these pictures the film may show, for whoever draws it; none that can't be
    checked. Whether Immich still has them is asked when they are drawn."""
    wanted = tuple(asset_ids)
    try:
        return frozenset(wanted) - _refused(params, wanted).keys()
    except Exception:  # WHY: what can't be checked isn't shown, and the film goes on without
        logger.debug("The extra pictures could not be checked", exc_info=True)
        return frozenset()


def _refused(params: GenerationParams, wanted: Collection[str]) -> dict[str, str]:
    """Which of these pictures the film may not show, and why."""
    if params.film_effects is not None:
        sent = params.film_effects.pictures
        return dict.fromkeys(set(wanted) - sent, "the app didn't let them through")
    # A run may show what a wall may not repeat: the plan held each unit to its own rule.
    vetted = vetted_pictures(params)
    never = "the film's checks never let them through"
    refused = {key: never for key in wanted if vetted.picture(key) is None}
    store = opened_store(params.config)
    if store is None:
        raise _NotAvailable("no store is open")
    ruled_out = never_auto_ids(load_flags(store, wanted))
    return dict.fromkeys(ruled_out, "you asked never to use them") | refused


def vetted_pictures(params: GenerationParams) -> GroupMaterial:
    """What the film's own search let through; nothing for a cut that kept none."""
    if params.editorial_attempt_dir is None:
        return GroupMaterial()
    plan = json.loads((params.editorial_attempt_dir / PLAN_FILE).read_text())
    found = plan.get(GROUP_MATERIAL)
    return GroupMaterial() if found is None else GroupMaterial.from_record(found)


def _file(
    params: GenerationParams,
    asset_id: str,
    refused: str | None,
    folder: Path,
) -> PictureFile:
    if refused is not None:
        raise _NotAvailable(refused)
    if params.client is None:
        raise _NotAvailable("there is no connection to Immich")
    try:
        # Even with the file at hand: it says nothing of what happened to the picture since.
        asset = params.client.get_asset(asset_id)
    except ImmichNotFoundError:
        raise _NotAvailable("they are gone from Immich") from None
    if asset.is_trashed or asset.is_video or not_on_the_timeline(asset):
        raise _NotAvailable("they are in the trash, archived, hidden or locked")
    path = source_photo_path(asset, folder)
    if not path.is_file():
        download_photo(params.client.download_asset, asset, path)
    return PictureFile(asset, path)
