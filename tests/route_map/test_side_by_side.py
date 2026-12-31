"""How many parts of a map's ground are worked on at once, and that all of them are."""

from __future__ import annotations

import pytest

from immich_memories.route_map.side_by_side import at_once, side_by_side

GB = 1_000_000_000


@pytest.mark.parametrize(
    ("memory", "cpus", "parts"), [(None, 16, 1), (2 * GB, 16, 1), (8 * GB, 16, 5), (64 * GB, 4, 4)]
)
def test_a_small_container_works_on_one_part_after_the_other(memory, cpus, parts):
    assert at_once(memory, cpus, 100_000_000) == parts


@pytest.mark.parametrize("each", [1, 10**15])
def test_every_part_is_done_and_what_goes_wrong_is_told(each):
    done = set()
    side_by_side(done.add, range(50), each)
    assert done == set(range(50))

    with pytest.raises(ZeroDivisionError):
        side_by_side(lambda part: 1 // (part - 7), range(50), each)
