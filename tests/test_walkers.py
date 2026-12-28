"""Who somebody on a video can be, and whether two videos are the same recording."""

from __future__ import annotations

import base64
from datetime import UTC, datetime, timedelta

import pytest

from immich_memories.analysis.dynamic.walkers import one_recording, who_walks
from immich_memories.api.models import Person
from tests.conftest import make_asset

DAY = datetime(2030, 6, 1, 12, tzinfo=UTC)
KIT, REMY = (Person(id=name, birthDate=datetime(2026, 3, 1)) for name in ("kit", "remy"))
ALEX = Person(id="alex", birthDate=datetime(1990, 3, 1))
UNDATED = Person(id="sasha")


def _asset(name, *people, hours=0.0):
    asset = make_asset(name, file_created_at=DAY + timedelta(hours=hours))
    asset.people = list(people)
    return asset


@pytest.mark.parametrize(
    ("caption", "on_it", "around", "expected"),
    [
        ("A child walks away", (KIT,), (), "kit"),
        ("A child walks away", (KIT, ALEX), (), "kit"),
        ("A man walks behind a child", (KIT, ALEX), (), "alex"),
        ("A child walks away", (), (KIT, ALEX), "kit"),
        ("A child walks away", (ALEX,), (KIT,), "kit"),
        ("A child walks away", (KIT, REMY), (), None),
        ("A child walks away", (), (KIT, REMY), None),
        ("A child walks away", (UNDATED,), (), None),
        ("A man walks away", (KIT,), (), None),
        ("Somebody walks away", (KIT,), (), None),
        ("", (KIT,), (), None),
    ],
)
def test_who_it_can_be(caption, on_it, around, expected):
    video = _asset("walk", *on_it)
    library = [video, _asset("near", *around, hours=2)]

    found = who_walks(video, caption, library)

    assert (found and found.id) == expected


def test_a_picture_from_another_part_of_the_day_says_nothing():
    video = _asset("walk")

    assert who_walks(video, "A child walks", [video, _asset("later", KIT, hours=4)]) is None


def test_nobody_walks_before_they_are_born():
    unborn = Person(id="kit", birthDate=datetime(2031, 1, 1))

    assert who_walks(_asset("walk", unborn), "A child walks", []) is None


def _hash(*values):
    return base64.b64encode(bytes(values)).decode()


@pytest.mark.parametrize(
    ("one", "other", "same"),
    [
        (_hash(10, 200, 30), _hash(10, 200, 30), True),
        (_hash(10, 200, 30), _hash(12, 199, 31), True),
        (_hash(10, 200, 30), _hash(60, 120, 30), False),
        (_hash(10, 200, 30), _hash(10, 200, 30, 4), False),
        (None, _hash(10, 200, 30), True),
        (_hash(10, 200, 30), "not a hash!", True),
    ],
)
def test_one_recording_kept_twice(one, other, same):
    assert one_recording(one, other) is same
