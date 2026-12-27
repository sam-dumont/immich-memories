"""Music recorded there takes the soundtrack's place; music an app added gives way to it."""

from __future__ import annotations

import pytest

from immich_memories.analysis.runtime.ports import _tag_music


@pytest.mark.parametrize(
    ("carrier", "share", "has_music", "sound_off"),
    [
        ({"kind": "video", "asset_id": "concert"}, 0.8, True, False),
        ({"kind": "video", "asset_id": "montage", "edited_export": True}, 0.8, False, True),
        ({"kind": "video", "asset_id": "talk", "edited_export": True}, 0.1, False, False),
    ],
)
def test_whose_music_plays(carrier: dict, share: float, has_music: bool, sound_off: bool) -> None:
    _tag_music([carrier], lambda _asset_id: share)

    assert (carrier["has_music"], carrier["sound_off"]) == (has_music, sound_off)
