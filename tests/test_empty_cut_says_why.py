"""An empty cut says why: what each admission rule dropped, and the setting that keeps them.

The cuts here run the production planner at the Basic tier (`metadata_only`, no model) over
Immich asset records, so the counts are the admission's own decisions, not a fake's.
"""

from __future__ import annotations

import hashlib
import io
import json
from datetime import datetime
from types import SimpleNamespace

import pytest

from immich_memories.api.models import Asset, MetadataSearchResult, Person
from immich_memories.cli.empty_cut import empty_cut_message, stop_for_empty_cut
from immich_memories.timeperiod import DateRange
from tests.immich_fakes import fake_immich_client
from tests.test_capture_local_time import picture

MAY = DateRange(datetime(2024, 5, 1), datetime(2024, 5, 31, 23, 59, 59))


def _preview(key: str) -> bytes:
    import numpy as np
    from PIL import Image

    seed = int.from_bytes(hashlib.sha256(key.encode()).digest()[:4])
    pixels = np.random.default_rng(seed).integers(30, 220, (128, 128, 3), dtype=np.uint8)
    out = io.BytesIO()
    Image.fromarray(pixels).save(out, format="JPEG")
    return out.getvalue()


def _basic_cut(tmp_path, sources: list[Asset], *, accept_any_provenance: bool = False, client=None):
    """The Basic cut of `sources` over May: its result, and the attempt directory it kept."""
    from immich_memories.analysis.runtime.composition import (
        EditorialRunContext,
        build_editorial_planner,
    )
    from immich_memories.analysis.runtime.ports import EditorialRuntimePorts
    from immich_memories.analysis.runtime.smart_pipeline import SmartPipeline
    from immich_memories.analysis.sources.pool import EditorialSourcePool
    from immich_memories.cache.thumbnail_cache import ThumbnailCache
    from immich_memories.config.loader import Config

    config = Config(cache={"directory": str(tmp_path / "cache")})
    config.editorial.preparation.tier = "metadata_only"

    def forbidden(*args, **kwargs):
        raise AssertionError("a Basic cut constructed an inference transport")

    planner = build_editorial_planner(
        source_pool=EditorialSourcePool(tuple(sources), ()),
        client=object() if client is None else client,
        config=config,
        thumbnail_cache=ThumbnailCache(tmp_path / "thumbnails"),
        context=EditorialRunContext(
            "empty-cut",
            "fixture",
            "custom",
            (MAY,),
            60,
            tmp_path / "artifacts",
            accept_any_provenance=accept_any_provenance,
        ),
        ports=EditorialRuntimePorts(
            load_people=lambda: {},
            fetch_preview=lambda _client, key: _preview(key),
            episode_requester_factory=forbidden,
        ),
    )
    _, result = SmartPipeline(planner=planner).run_editorial_source(list(sources))
    return result, planner.last_attempt_directory


def _immich_reads():
    # WHY: the Immich read boundary the planner asks for faces, OCR, version and stacks; the
    # autospec refuses any call the real client would.
    client = fake_immich_client()
    client.get_asset_faces.return_value = []
    client.get_server_info.return_value = SimpleNamespace(major=3, minor=3, version_string="3.3.0")
    client.get_asset_ocr_text.return_value = None
    client.search_metadata.return_value = MetadataSearchResult()
    client.get_stacks.return_value = []
    return client


def _downloaded(key: str, day: int) -> Asset:
    """A still saved from a chat: phone-sized, no camera make or model in its metadata."""
    return picture(key, datetime(2024, 5, day, 12)).model_copy(
        update={
            "exif_info": None,
            "original_file_name": f"download-{key}.jpg",
            "width": 1280,
            "height": 960,
        }
    )


def _library_without_camera_metadata() -> list[Asset]:
    """Six chat downloads of one named person: Immich tags them, so each shows somebody."""
    someone = Person(id="person-a", name="Alex")
    return [
        _downloaded(f"saved-{n:02}", 2 + n).model_copy(update={"people": [someone]})
        for n in range(6)
    ]


def test_a_library_without_camera_metadata_names_the_flag_that_keeps_it(tmp_path):
    result, _ = _basic_cut(tmp_path, _library_without_camera_metadata())

    assert result.selected_clips == []
    assert empty_cut_message(result.stats["admission_drops"]) == (
        "No pictures left for this film: 6 found, 6 dropped.\n"
        "  6 have no camera metadata (exported, downloaded or forwarded copies)\n"
        "Use --accept-any-provenance (web: Length and pictures > Accept forwarded and "
        "downloaded media) to keep them."
    )


def test_with_the_flag_the_same_library_makes_a_cut(tmp_path):
    result, _ = _basic_cut(
        tmp_path,
        _library_without_camera_metadata(),
        accept_any_provenance=True,
        client=_immich_reads(),
    )

    assert result.selected_clips
    assert "admission_drops" not in result.stats


def test_the_cut_record_keeps_the_counts_for_the_web_page(tmp_path):
    _, attempt = _basic_cut(tmp_path, _library_without_camera_metadata())

    record = json.loads((attempt / "status.private.json").read_text())
    assert record["admission_drops"] == {
        "found": 6,
        "dropped": [{"kind": "provenance", "count": 6}],
        "fix": "accept_any_provenance",
    }


def test_when_the_dates_drop_the_most_no_provenance_flag_is_offered(tmp_path):
    june = [picture(f"june-{n}", datetime(2024, 6, 2 + n, 12)) for n in range(4)]
    sources = [_downloaded("saved", 3), *june]

    result, _ = _basic_cut(tmp_path, sources)

    message = empty_cut_message(result.stats["admission_drops"])
    assert message.splitlines() == [
        "No pictures left for this film: 5 found, 5 dropped.",
        "  4 fall outside the film's dates",
        "  1 has no camera metadata (an exported, downloaded or forwarded copy)",
    ]
    assert "--accept-any-provenance" not in message


def test_an_empty_cut_ends_the_run_as_a_failure(tmp_path):
    result, _ = _basic_cut(tmp_path, _library_without_camera_metadata())

    with pytest.raises(SystemExit) as stopped:
        stop_for_empty_cut(result.stats["admission_drops"])

    assert stopped.value.code == 1
