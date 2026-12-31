"""A cut keeps the exact inputs its render used, so a later render starts from the same objects."""

from __future__ import annotations

import json
from datetime import UTC, datetime

from immich_memories.analysis.runtime.plan import EditorialSelection
from immich_memories.api.models import AssetType
from immich_memories.processing.render_inputs import (
    RENDER_INPUTS_FILE,
    read_render_inputs,
    write_render_inputs,
)
from tests.conftest import make_clip


def test_render_inputs_come_back_exactly_including_a_live_certificate(tmp_path):
    still = make_clip("still-1", duration=5, file_created_at=datetime(2024, 6, 1, tzinfo=UTC))
    still.asset.type = AssetType.IMAGE
    live = make_clip("live-1", duration=3, file_created_at=datetime(2024, 6, 2, tzinfo=UTC))
    live.asset.type = AssetType.IMAGE
    live.asset.live_photo_video_id = "live-1-motion"
    live.editorial_live_manifest = {
        "version": "editorial-live-render-v1",
        "selected_interval": [0, 2],
    }
    selections = (
        EditorialSelection("still-1", 0.0, 3.0, "still"),
        EditorialSelection("live-1", 0.0, 2.0, "motion"),
    )
    binding = {
        "policy": {"a": 1},
        "sha256": "abc",
        "source_ids": ["still-1", "live-1"],
        "timeline": {},
    }

    write_render_inputs(
        tmp_path, [still, live], selections, {"still-1": (0.0, 3.0), "live-1": (0.0, 2.0)}, binding
    )
    restored = read_render_inputs(tmp_path)

    assert restored is not None
    assert [clip.asset.id for clip in restored.clips] == ["still-1", "live-1"]
    assert restored.clips[1] == live
    assert restored.selections == selections
    assert restored.segments == {"still-1": (0.0, 3.0), "live-1": (0.0, 2.0)}
    assert restored.binding == binding


def test_an_older_version_meets_only_the_fields_a_cut_uses(tmp_path):
    """1.2 refuses a selection with a field it doesn't know, whatever that field holds."""
    clips = [
        make_clip(name, duration=9, file_created_at=datetime(2024, 6, 1, tzinfo=UTC))
        for name in ("plain", "edited")
    ]
    selections = (
        EditorialSelection("plain", 0.0, 3.0, "motion"),
        EditorialSelection("edited", 0.0, 3.0, "motion", sound_off=True),
    )

    write_render_inputs(
        tmp_path, clips, selections, {"plain": (0.0, 3.0), "edited": (0.0, 3.0)}, {"policy": {}}
    )

    record = json.loads((tmp_path / RENDER_INPUTS_FILE).read_text())
    plain, edited = record["selections"]
    # Without `speech`, a cut reads as one from before it was kept.
    assert plain.keys() == {"asset_id", "start_time", "end_time", "render_mode", "speech"}
    assert edited.keys() - plain.keys() == {"sound_off"}
    restored = read_render_inputs(tmp_path)
    assert restored is not None
    assert restored.selections == selections


def test_a_cut_made_before_render_inputs_existed_reads_as_none(tmp_path):
    assert read_render_inputs(tmp_path) is None


def test_a_cut_kept_before_selections_held_speech_reads_it_off_its_plan(tmp_path):
    """#2474: a saved cut renders with J and L cuts too; its plan's carriers kept the speech."""
    video = make_clip("video-1", duration=9, file_created_at=datetime(2024, 6, 1, tzinfo=UTC))
    write_render_inputs(
        tmp_path,
        [video],
        (EditorialSelection("video-1", 2.0, 6.0, "motion"),),
        {"video-1": (2.0, 6.0)},
        {"policy": {}},
    )
    record = json.loads((tmp_path / "render-inputs.private.json").read_text())
    for row in record["selections"]:
        del row["speech"]
    (tmp_path / "render-inputs.private.json").write_text(json.dumps(record))
    (tmp_path / "plan.private.json").write_text(
        json.dumps({"carriers": [{"asset_id": "video-1", "speech_regions": [[5.5, 6.4]]}]})
    )

    restored = read_render_inputs(tmp_path)

    assert restored is not None
    assert restored.selections[0].speech == ((5.5, 6.4),)


def test_the_speech_a_selection_heard_comes_back_with_it(tmp_path):
    video = make_clip("video-1", duration=9, file_created_at=datetime(2024, 6, 1, tzinfo=UTC))
    selection = EditorialSelection("video-1", 2.0, 6.0, "motion", speech=((5.5, 6.4),))
    write_render_inputs(tmp_path, [video], (selection,), {"video-1": (2.0, 6.0)}, {"policy": {}})
    restored = read_render_inputs(tmp_path)
    assert restored is not None and restored.selections == (selection,)
