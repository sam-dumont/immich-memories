"""How lively a film's own shots look, read once and kept with their other readings.

Only a film's shots are read, never a library. The selection has kept the scene print of most of
them, so a reading is a sum over numbers on disk; the encoder runs for a shot without one.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from contextlib import closing

from immich_memories.analysis.preparation.scene_prints import (
    CachedScenePrints,
    pinned_encoder,
    scene_prints_path,
)
from immich_memories.analysis.sources.thumbnail_prefetch import cached_preview_bytes
from immich_memories.cache.embedding_cache import HeadFactStore
from immich_memories.cache.thumbnail_cache import ThumbnailCache
from immich_memories.config.loader import Config
from immich_memories.triage.heads import HeadFact
from immich_memories.triage.liveliness import PICTURE_HEAD, PICTURE_VERSION, LivelinessHead

logger = logging.getLogger(__name__)


def liveliness_of(
    config: Config, bank: HeadFactStore, asset_ids: Iterable[str]
) -> dict[str, HeadFact]:
    """The reading of each of these shots; one without a preview or a print has none."""
    wanted = sorted(set(asset_ids))
    known = bank.facts_for(wanted, head=PICTURE_HEAD, version=PICTURE_VERSION)
    missing = [asset_id for asset_id in wanted if asset_id not in known]
    if not missing:
        return known
    try:
        read = _read(config, missing)
    except Exception as exc:  # WHY: it sets the pace alone; no film fails for it
        logger.warning("How lively the shots look could not be read (%s)", type(exc).__name__)
        return known
    bank.remember_facts(
        {asset_id: [fact] for asset_id, fact in read.items()},
        encoder_key=LivelinessHead.load().encoder_key,
    )
    return known | read


def _read(config: Config, asset_ids: list[str]) -> dict[str, HeadFact]:
    previews = ThumbnailCache(
        cache_dir=config.cache.cache_path / "thumbnails",
        max_size_mb=config.cache.thumbnail_cache_max_size_mb,
    )
    prints = CachedScenePrints(
        scene_prints_path(config.editorial.resolve_bank_root(config.cache.cache_path)),
        lambda asset_id: cached_preview_bytes(previews, asset_id),
        open_encoder=pinned_encoder(config.triage.encoder_path, config.triage.provider),
    )
    head, found = LivelinessHead.load(), {}
    with closing(prints):
        for asset_id in asset_ids:
            try:
                scene_print = prints(asset_id)
            except (OSError, ValueError):  # a preview that is no picture costs its own reading
                continue
            if scene_print is not None:
                found[asset_id] = HeadFact(
                    PICTURE_HEAD, "lively", head.read(scene_print), PICTURE_VERSION
                )
    return found
