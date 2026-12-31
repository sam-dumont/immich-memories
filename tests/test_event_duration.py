"""An event's film is as long as the different shots of its hours, up to three minutes."""

from __future__ import annotations

import base64
import json
import random
from datetime import UTC, datetime, timedelta

import pytest

from immich_memories.api.models import Asset, AssetType, VideoClipInfo
from immich_memories.cli.film_length import decide_duration
from immich_memories.config.loader import Config
from immich_memories.processing.editorial_timing import (
    EditorialTimingPolicy,
    bind_editorial_timeline,
    build_editorial_timing_policy,
    read_editorial_timeline,
)

MORNING = datetime(2030, 7, 6, 9, 0, tzinfo=UTC)
TITLES = 6.0
# What the products ask for before the material is counted; an album and a trip ask for nothing.
PRESETS = {"special_day": 180.0, "year_in_review": 600.0, "monthly_highlights": 60.0}


def _look(light: int, yellow: int = 32, red: int = 32) -> str:
    """The thumbhash of a plain picture: three averages, no detail."""
    header = light | yellow << 6 | red << 12
    return base64.b64encode(header.to_bytes(3, "little") + bytes([7, 0]) + bytes(20)).decode()


# 45 looks, no two alike, and neighbours in the list far apart.
LOOKS = [
    _look(light, yellow, red)
    for light in range(2, 63, 15)
    for red in (0, 32, 63)
    for yellow in (0, 32, 63)
]


def _photo(index: int, when: datetime, look: str | None) -> Asset:
    return Asset(
        id=f"p-{index}",
        type=AssetType.IMAGE,
        fileCreatedAt=when,
        fileModifiedAt=when,
        updatedAt=when,
        thumbhash=look,
    )


def _busy_spells(
    spells: int, *, every: timedelta, start: datetime = MORNING, first: int = 0
) -> list[Asset]:
    """Spells of four pictures within 90 seconds, each picture with a look of its own."""
    return [
        _photo(
            first + spell * 4 + shot,
            start + every * spell + timedelta(seconds=30 * shot),
            LOOKS[(first + spell * 4 + shot) % len(LOOKS)],
        )
        for spell in range(spells)
        for shot in range(4)
    ]


def _two_days(apart: int) -> list[Asset]:
    hourly = timedelta(hours=1)
    return [
        *_busy_spells(4, every=hourly),
        *_busy_spells(4, every=hourly, start=MORNING + timedelta(days=apart), first=16),
    ]


def _length(photos, memory_type="album", *, clips=(), requested=None, source=None):
    return decide_duration(
        requested,
        requested_source=source,
        preset_duration=PRESETS.get(memory_type),
        memory_type=memory_type,
        clips=list(clips),
        photos=photos,
        config=Config(),
    )


def _clips(photos: list[Asset]) -> list[VideoClipInfo]:
    return [
        VideoClipInfo(
            asset=photo.model_copy(update={"type": AssetType.VIDEO}),
            duration_seconds=20.0,
            width=1920,
            height=1080,
        )
        for photo in photos
    ]


def test_a_busy_hour_counts_every_different_picture():
    """Four sides of the start line in 90 seconds are four shots, not one."""
    decision = _length(_busy_spells(6, every=timedelta(hours=1)))

    # A supporting still holds 3.5 s in the cut, whatever the photo duration says.
    assert decision.seconds == decision.capacity_seconds == 24 * 3.5 + TITLES


def test_one_busy_hour_cannot_fill_the_film():
    photos = _busy_spells(6, every=timedelta(minutes=8))

    assert _length(photos).capacity_seconds == 8 * 3.5 + TITLES


def test_an_event_stops_at_three_minutes():
    assert _length([], clips=_clips(_busy_spells(15, every=timedelta(hours=1)))).seconds == 180


def test_a_weekend_is_one_event():
    assert _length(_two_days(1)).seconds == 115  # 32 photos of 3.5 s, and the titles: 118 s


def test_the_same_weekend_as_a_trip_keeps_the_trip_length():
    # Eight photos at least five minutes apart, as before.
    assert _length(_two_days(1), "trip").seconds == 35


@pytest.mark.parametrize("days_apart", [2, 7])
def test_an_album_over_more_days_keeps_its_length(days_apart):
    assert _length(_two_days(days_apart)).seconds == 35


@pytest.mark.parametrize("hours", [1, 8])
def test_one_picture_taken_over_and_over_does_not_make_a_long_film(hours):
    """A tripod running all afternoon: nearly the same picture, never quite the same hash."""
    shaky = random.Random(7)
    photos = [
        _photo(
            n,
            MORNING + timedelta(hours=hours) * n / 200,
            _look(30 + shaky.randint(-2, 2), 32 + shaky.randint(-2, 2), 32 + shaky.randint(-2, 2)),
        )
        for n in range(200)
    ]

    before = _length([photo.model_copy(update={"thumbhash": None}) for photo in photos])

    assert _length(photos).seconds == before.seconds <= 60


def test_an_event_is_never_shorter_than_it_was():
    """Nine photos ten minutes apart all look the same: they still count as they always did."""
    photos = [_photo(n, MORNING + timedelta(minutes=10 * n), _look(30)) for n in range(9)]

    assert _length(photos).seconds == 40
    assert _length(photos, "special_day").seconds == 40


def test_a_special_day_counts_its_busy_minutes_too():
    photos = _busy_spells(6, every=timedelta(hours=1))

    assert _length(photos, "special_day").seconds == 90


def test_videos_count_at_the_length_they_play():
    clips = _clips(_busy_spells(6, every=timedelta(hours=1)))

    assert _length([], clips=clips).capacity_seconds == 24 * 5 + TITLES


@pytest.mark.parametrize("look", [None, "", "not a hash", "AAAA"])
def test_a_picture_with_no_readable_look_counts_as_it_did(look):
    photos = [
        photo.model_copy(update={"thumbhash": look})
        for photo in _busy_spells(6, every=timedelta(hours=1))
    ]

    assert _length(photos).seconds == 30


@pytest.mark.parametrize(
    "memory_type",
    [
        "trip",
        "monthly_highlights",
        "year_in_review",
        "season",
        "person_spotlight",
        "multi_person",
        "on_this_day",
        "holiday",
        None,
    ],
)
def test_every_other_film_ignores_the_look(memory_type):
    photos = _busy_spells(6, every=timedelta(hours=1))
    blind = [photo.model_copy(update={"thumbhash": None}) for photo in photos]

    assert _length(photos, memory_type) == _length(blind, memory_type)


@pytest.mark.parametrize("memory_type", ["album", "special_day"])
@pytest.mark.parametrize("source", ["--duration", "--short-form"])
def test_a_length_somebody_set_is_left_as_asked(memory_type, source):
    photos = _busy_spells(6, every=timedelta(hours=1))

    decision = _length(photos, memory_type, requested=25.0, source=source)

    assert (decision.seconds, decision.source) == (25.0, source)


# The saved timing


def _policy(maps: float) -> EditorialTimingPolicy:
    return build_editorial_timing_policy(
        config=Config(), target_seconds=80.0, memory_type="album", map_seconds=maps
    )


def _bound(maps: float) -> dict:
    policy = _policy(maps)
    timeline = policy.resolve(
        [{"asset_id": "p-0", "seconds": 4.0}], {"p-0": _photo(0, MORNING, None)}
    )
    return bind_editorial_timeline(policy, timeline, ["p-0"])


def test_the_maps_time_is_saved_apart_from_the_photos_budget():
    timeline = read_editorial_timeline(json.loads(json.dumps(_bound(26.4))))

    assert timeline.map_seconds == 26.4
    assert timeline.content_budget == read_editorial_timeline(_bound(0.0)).content_budget
    assert _policy(26.4).selection_budget({}) == _policy(0.0).selection_budget({})


def test_a_film_without_maps_saves_the_timing_it_always_did():
    """A render worker of an older version, and cuts already saved, know no such field."""
    binding = _bound(0.0)

    assert "map_seconds" not in binding["timeline"]
    assert "map_seconds" not in binding["policy"]
    assert read_editorial_timeline(binding).map_seconds == 0.0


@pytest.mark.parametrize("seconds", [-1.0, float("inf"), float("nan")])
def test_a_map_time_that_is_no_time_is_refused(seconds):
    with pytest.raises(ValueError, match="finite and nonnegative"):
        _policy(seconds)
