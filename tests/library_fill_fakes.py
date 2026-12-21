"""A small library for the library fill's tests: pictures by month, and a preparation stand-in.

The stand-in banks the same pixel facts a metadata-only preparation banks, into the real store,
so what the fill finds owed next time is what the store says, as in production.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from unittest.mock import create_autospec

import sqlalchemy as sa

from immich_memories.analysis.preparation.acquire import PreparationResult
from immich_memories.analysis.preparation.detectors import MARQO_HEAD
from immich_memories.api.models import Asset, AssetType
from immich_memories.api.sync_client import SyncImmichClient
from immich_memories.automation.library_fill import FillPorts
from immich_memories.config.loader import Config
from immich_memories.config.models.editorial_preparation import EditorialPreparationConfig
from immich_memories.db import Store
from immich_memories.db.tables.annotations import pixel_facts
from immich_memories.store.editorial_preparation import heads_missing_for
from immich_memories.timeperiod import DateRange
from tests.annotation_rows import add_rows, count_rows

PRODUCER = Config().editorial.pixel_producer_key
START = datetime(2026, 12, 20, 2, 0, tzinfo=UTC)


def metadata_only() -> Config:
    """A NAS-tier config: preparation owes pixel facts and face reads, no model, no reader."""
    config = Config()
    config.immich.url = "https://immich.example.test"
    config.immich.api_key = "test-key"
    config.editorial.preparation = EditorialPreparationConfig(tier="metadata_only")
    config.editorial.reader = "rules"
    return config


def models_tier() -> Config:
    """A tier that runs the model heads, the exposure head included, but no captions."""
    config = metadata_only()
    config.editorial.preparation = EditorialPreparationConfig(tier="no_captions")
    config.editorial.detectors_enabled = True
    return config


def picture(asset_id: str, taken: datetime, *, clip: str | None = None) -> Asset:
    """A still taken at `taken`; with `clip`, a Live Photo whose attached clip has that id."""
    return Asset(
        id=asset_id,
        type=AssetType.IMAGE,
        fileCreatedAt=taken,
        fileModifiedAt=taken,
        updatedAt=taken,
        originalFileName=f"IMG_{asset_id}.JPG",
        livePhotoVideoId=clip,
    )


def library(per_month: dict[str, int]) -> list[Asset]:
    """`per_month` pictures in each `YYYY-MM`, one an hour from the 1st at noon."""
    pictures = []
    for month, count in per_month.items():
        first = datetime.fromisoformat(f"{month}-01T12:00:00+00:00")
        pictures += [
            picture(f"{month}-{day:02d}", first + timedelta(hours=day)) for day in range(count)
        ]
    return pictures


def immich(pictures: Sequence[Asset]):
    """An Immich client, autospecced from the real one, holding `pictures` with no faces."""
    client = create_autospec(SyncImmichClient, instance=True)
    client.get_available_years.return_value = sorted(
        {p.file_created_at.year for p in pictures}, reverse=True
    )
    client.get_asset_faces.return_value = []
    return client


class Clock:
    """The fill's clock; a preparation pass moves it on by `per_pass`."""

    def __init__(self, now: datetime = START, per_pass: timedelta = timedelta(0)) -> None:
        self.now = now
        self.per_pass = per_pass

    def __call__(self) -> datetime:
        return self.now


class Preparation:
    """Stands in for `run_preparation`: banks each picture's pixel facts, in the order asked.

    On a tier that runs the models it banks each head's answer too, and the exposure head's
    answer for a Live Photo's attached clip unless `reads_clips` is off.
    """

    def __init__(
        self, store: Store, clock: Clock, *, down: bool = False, reads_clips: bool = True
    ) -> None:
        self.store = store
        self.clock = clock
        self.down = down
        self.reads_clips = reads_clips
        self.asked: list[str] = []
        add_rows(
            store,
            "pixel_facts_thresholds",
            {"name": "sharpness_p10", "value": 10.0, "producer_key": PRODUCER, "n": 1},
        ) if not count_rows(store, "pixel_facts_thresholds") else None

    def __call__(self, _client, config: Config, assets: Sequence[Asset]) -> PreparationResult:
        ids = [asset.id for asset in assets]
        self.asked += ids
        self.clock.now += self.clock.per_pass
        if self.down:
            return PreparationResult(
                requested=len(ids),
                missing_by_producer={"pixel": tuple(ids)},
                failures={f"pixel:{asset_id}": "connection refused" for asset_id in ids},
            )
        producer = config.editorial.pixel_producer_key
        with self.store.connect() as connection:
            measured = set(connection.execute(sa.select(pixel_facts.c.asset_id)).scalars())
        add_rows(
            self.store,
            "pixel_facts",
            *(
                {
                    "asset_id": asset_id,
                    "producer_key": producer,
                    "sharpness": 50.0,
                    "brightness": 120.0,
                    "contrast": 40.0,
                    "dark_fraction": 0.1,
                    "bright_fraction": 0.1,
                }
                for asset_id in ids
                if asset_id not in measured
            ),
        )
        if config.editorial.preparation.demands_models:
            self._bank_heads(config, assets)
        return PreparationResult(requested=len(ids), missing_by_producer={}, failures={})

    def _bank_heads(self, config: Config, assets: Sequence[Asset]) -> None:
        owed = {head: [a.id for a in assets] for head in config.editorial.active_head_versions}
        if self.reads_clips and MARQO_HEAD in owed:
            owed[MARQO_HEAD] += [a.live_photo_video_id for a in assets if a.live_photo_video_id]
        rows = [
            {
                "asset_id": asset_id,
                "head": head,
                "version": version,
                "label": "no",
                "confidence": 0.9,
            }
            for head, version in config.editorial.active_head_versions.items()
            # A picture a film already prepared keeps its answer, as the real upsert does.
            for asset_id in heads_missing_for(self.store, owed[head], head, version)
        ]
        add_rows(self.store, "head_facts", *rows)


def ports(pictures: Sequence[Asset], preparation: Preparation, **overrides) -> FillPorts:
    """The fill's boundaries over `pictures`: the survey answers each window from them."""

    def survey(_client, _config, window: DateRange) -> list[Asset]:
        return [
            p
            for p in pictures
            if window.start <= p.file_created_at.replace(tzinfo=None) <= window.end
        ]

    return FillPorts(survey=survey, prepare=preparation, **overrides)
