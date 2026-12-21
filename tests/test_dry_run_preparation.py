"""`generate --dry-run` says what preparation the period still needs (#2154).

It used to print "coverage checked at selection" and nothing else, while the docs promise a
preview of the required preparation, the way the `--ask` dry run already gives one.
"""

from __future__ import annotations

from immich_memories.analysis.preparation.scope import owed_by_producer, unprepared_pictures
from immich_memories.api.models import Asset
from immich_memories.config.loader import Config
from immich_memories.config.models.editorial_preparation import EditorialPreparationConfig
from tests.annotation_rows import add_rows, annotation_store
from tests.library_fill_fakes import START, Clock, Preparation, models_tier, picture

PRODUCER = Config().editorial.pixel_producer_key


def _stills(*asset_ids: str) -> list[Asset]:
    return [picture(asset_id, START) for asset_id in asset_ids]


def _metadata_only() -> Config:
    config = Config()
    config.editorial.preparation = EditorialPreparationConfig(tier="metadata_only")
    return config


def _measure(store, *asset_ids: str) -> None:
    add_rows(
        store,
        "pixel_facts_thresholds",
        {"name": "sharpness_p10", "value": 10.0, "producer_key": PRODUCER, "n": 1},
    )
    add_rows(
        store,
        "pixel_facts",
        *(
            {
                "asset_id": asset_id,
                "producer_key": PRODUCER,
                "sharpness": 50.0,
                "brightness": 120.0,
                "contrast": 40.0,
                "dark_fraction": 0.1,
                "bright_fraction": 0.1,
            }
            for asset_id in asset_ids
        ),
    )


def test_a_period_nothing_read_yet_needs_every_picture_prepared():
    needed = unprepared_pictures(_metadata_only(), annotation_store(), _stills("a", "b", "c"))

    assert needed.pictures == 3
    assert needed.of == 3


def test_pictures_already_prepared_are_not_counted():
    store = annotation_store()
    _measure(store, "a")

    needed = unprepared_pictures(_metadata_only(), store, _stills("a", "b", "c"))

    assert needed.pictures == 2
    assert "2 of 3 pictures in this period aren't prepared yet" in needed.line()


def test_a_prepared_period_says_so():
    store = annotation_store()
    _measure(store, "a", "b")

    needed = unprepared_pictures(_metadata_only(), store, _stills("a", "b"))

    assert needed.pictures == 0
    assert needed.line() == "all 2 pictures in this period are prepared"


def test_the_dry_run_prints_what_the_period_still_needs(capsys):
    from pathlib import Path
    from types import SimpleNamespace

    from immich_memories.cli._generation_preview import print_dry_run_preparation
    from immich_memories.processing.output_canvas import OutputCanvas

    _measure(annotation_store(), "a")
    print_dry_run_preparation(
        context=SimpleNamespace(product="monthly_highlights", label="June 2024", target_seconds=60),
        assets=[],
        photos=_stills("a", "b"),
        output_canvas=OutputCanvas(width=1920, height=1080, orientation="landscape"),
        output_path=Path("/films/june.mp4"),
        config=_metadata_only(),
        music=None,
        no_music=True,
        should_upload=False,
        album_name=None,
    )

    out = capsys.readouterr().out
    assert "Preparation: 1 of 2 pictures in this period aren't prepared yet (pixel facts 1)" in out


class TestLivePhotoClips:
    """An attached clip nobody has read is owed by its Live Photo (#3204)."""

    def _prepared_stills(self, config: Config):
        """A still and a Live Photo, both prepared; the Live Photo's clip never read."""
        pictures = [picture("still", START), picture("live", START, clip="clip-live")]
        store = annotation_store()
        Preparation(store, Clock(), reads_clips=False)(None, config, pictures)
        return store, pictures

    def test_a_live_photo_owes_its_unread_clip(self):
        store, pictures = self._prepared_stills(models_tier())

        needed = unprepared_pictures(models_tier(), store, pictures)

        assert (needed.pictures, needed.by_producer) == (1, {"Live Photo clips": 1})
        assert "1 of 2 pictures in this period aren't prepared yet" in needed.line()

    def test_a_clip_already_read_is_not_owed(self):
        store, pictures = self._prepared_stills(models_tier())
        Preparation(store, Clock())(None, models_tier(), pictures)

        assert owed_by_producer(models_tier(), store, pictures) == {}

    def test_a_pass_that_leaves_clips_to_refinement_owes_none(self):
        store, pictures = self._prepared_stills(models_tier())

        assert owed_by_producer(models_tier(), store, pictures, inspect_clips=False) == {}

    def test_a_tier_without_the_exposure_head_owes_no_clip(self):
        config = models_tier()
        config.editorial.detectors_enabled = False
        store, pictures = self._prepared_stills(config)

        assert owed_by_producer(config, store, pictures) == {}
