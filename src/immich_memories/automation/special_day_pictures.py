"""Which of a year's files the special-day scan reads: each picture once, and only what the
library's own camera made, with forwarded pictures set aside as evidence."""

from __future__ import annotations

import copy
import logging
from typing import Any

from immich_memories.analysis.corpus.picture_copies import picture_copies, starred_keepers

logger = logging.getLogger(__name__)


def one_file_per_picture(assets: list) -> list:
    """Each picture once, from its full-size file, with a star any of its files carries.

    A shared album stores a curated picture twice, the camera's file and a smaller copy under
    the same name at the same instant, and discovery counted both: a day looked twice its size.
    The fold is the editor's own (`corpus.picture_copies`); a file with no name is never folded.
    """
    named = [asset for asset in assets if getattr(asset, "original_file_name", None)]
    copies = picture_copies(named)
    if not copies:
        return assets
    starred = starred_keepers(copies, named)
    logger.info(
        "%d of %d files are other files of a picture; each counts once", len(copies), len(assets)
    )
    return [
        _with_star(asset) if asset.id in starred else asset
        for asset in assets
        if asset.id not in copies
    ]


def _with_star(asset: Any) -> Any:
    starred = copy.copy(asset)
    starred.is_favorite = True
    return starred


def shot_here(assets: list, analysis_config: Any) -> tuple[list, list]:
    """Whatever of this year the library's own camera made, and the pictures forwarded to it.

    Forwarded pictures (sent by someone else, or saved) are what a messaging app or a race's
    photographers left behind. They are evidence of a day the camera already made, never a day
    of their own: their time is when they were saved, and a film cannot use them. Screen
    recordings and the other excluded sources are neither.
    """
    from immich_memories.analysis.corpus.name_filter import from_an_excluded_source, not_shot_here

    if analysis_config is None:
        return assets, []
    patterns = getattr(analysis_config, "exclude_filename_patterns", ())
    stills_need_a_camera = getattr(analysis_config, "exclude_stills_without_camera_exif", False)
    kept: list = []
    forwarded: list = []
    for asset in assets:
        if not not_shot_here(asset, patterns=patterns, stills_need_a_camera=stills_need_a_camera):
            kept.append(asset)
        elif not from_an_excluded_source(getattr(asset, "original_file_name", None), patterns):
            forwarded.append(asset)
    if len(kept) < len(assets):
        logger.info(
            "Source filter: %d of %d assets were not shot here; %d forwarded kept as evidence",
            len(assets) - len(kept),
            len(assets),
            len(forwarded),
        )
    return kept, forwarded
