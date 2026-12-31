"""How many frames are drawn side by side."""

from __future__ import annotations

import pytest

from immich_memories.route_map.render import frames_at_once

GB = 1_000_000_000
HD, UHD = 1920 * 1080, 3840 * 2160


@pytest.mark.parametrize(
    ("pixels", "memory", "cpus", "frames"),
    [
        (HD, 64 * GB, 12, 3),
        (HD, 64 * GB, 2, 2),
        (HD, 2 * GB, 12, 3),
        (HD, None, 12, 1),
        (UHD, 64 * GB, 12, 1),
        (1280 * 720, 64 * GB, 12, 4),
    ],
)
def test_large_frames_are_drawn_one_after_the_other_on_any_machine(pixels, memory, cpus, frames):
    assert frames_at_once(pixels, memory, cpus) == frames


def test_a_frame_whose_ground_is_drawn_on_the_chip_leaves_room_for_others():
    assert frames_at_once(UHD, 64 * GB, 12, on_chip=True) == 2
    assert frames_at_once(HD, 64 * GB, 12, on_chip=True) == 4
