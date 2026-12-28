"""What counts as lively, from the labels the small classifiers give a picture."""

from __future__ import annotations

import pytest

from immich_memories.triage.activity import is_lively


@pytest.mark.parametrize("label", ["playing", "celebration", "performing", "sport-active"])
def test_people_on_the_move_are_lively(label):
    assert is_lively((("frame_kind", "one-person"), ("activity", label)))


@pytest.mark.parametrize("label", ["posing", "eating-drinking", "sightseeing", "other", "new"])
def test_people_at_rest_and_anything_unknown_are_not(label):
    assert not is_lively((("activity", label),))


def test_a_picture_nobody_read_is_not_lively():
    assert not is_lively(())
