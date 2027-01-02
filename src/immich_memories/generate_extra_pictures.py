"""The files of the extra pictures and videos a film shows, asked for when it is drawn.

`picture_files` is the one way a drawer gets a picture the cut doesn't have. The film's plan
already vetted it (`GroupMaterial`). A render may come months later, so this asks again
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
from immich_memories.analysis.dynamic.cost import CHAIN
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
    """A still or video that may be shown, with its current metadata and source file."""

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
        refused, videos = _checked(params, wanted)
        folder = directory / "photos"
        folder.mkdir(parents=True, exist_ok=True)
    except Exception:  # WHY: what can't be checked isn't shown, and the film goes on without
        logger.debug("The extra pictures could not be checked", exc_info=True)
        lost["they could not be checked"] = len(wanted)
        wanted = []
    for asset_id in wanted:
        try:
            files[asset_id] = _file(
                params, asset_id, refused.get(asset_id), folder, asset_id in videos
            )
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
        refused, _ = _checked(params, wanted)
        return frozenset(wanted) - refused.keys()
    except Exception:  # WHY: what can't be checked isn't shown, and the film goes on without
        logger.debug("The extra pictures could not be checked", exc_info=True)
        return frozenset()


def _checked(params: GenerationParams, wanted: Collection[str]) -> tuple[dict[str, str], set[str]]:
    """Which pictures the film may not show, and which it expects to be videos."""
    if params.film_effects is not None:
        sent = params.film_effects.pictures
        plan = params.film_effects.plan
        units = plan.units if plan else ()
        videos = {key for unit in units if unit.effect == CHAIN for key in unit.extra}
        return dict.fromkeys(set(wanted) - sent, "the app didn't let them through"), videos
    # A run may show what a wall may not repeat: the plan held each unit to its own rule.
    vetted = vetted_pictures(params)
    never = "the film's checks never let them through"
    videos = {piece.asset_id for piece in vetted.videos}
    refused = {key: never for key in wanted if key not in videos and vetted.picture(key) is None}
    store = opened_store(params.config)
    if store is None:
        raise _NotAvailable("no store is open")
    ruled_out = never_auto_ids(load_flags(store, wanted))
    return dict.fromkeys(ruled_out, "you asked never to use them") | refused, videos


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
    video: bool,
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
    if asset.is_trashed or not_on_the_timeline(asset):
        raise _NotAvailable("they are in the trash, archived, hidden or locked")
    if asset.is_video != video:
        raise _NotAvailable("the type of picture changed")
    path = source_photo_path(asset, folder)
    if not path.is_file():
        if video:
            # The measured window is on the original video's clock.
            params.client.download_asset(asset.id, path)
        else:
            download_photo(params.client.download_asset, asset, path)
    return PictureFile(asset, path)
