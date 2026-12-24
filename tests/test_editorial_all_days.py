"""A story shows its days, whatever cut it to size.

A seven-day hike held to 24 of its 75 moments was offered its first 24 by date, so days 4 to 6
(84 starred pictures) never reached a pick. A sixteen-day trip over its length lost its latest
shots one by one, so nothing of its last five days was left.
"""

from __future__ import annotations

import hashlib
import random
from collections import Counter
from collections.abc import Sequence
from datetime import date, timedelta

import pytest

from immich_memories.analysis.film.contract import StructurePlannerPorts
from immich_memories.analysis.selection.take_order import one_per_day_first
from immich_memories.analysis.selection.trim import trim_to_timing_budget
from immich_memories.analysis.stories.rule_reader import NoModelJudge, RuleStructureReader
from immich_memories.analysis.stories.shortlist import DepictedChoice
from immich_memories.analysis.stories.slots import allocate_partition_slots
from immich_memories.analysis.structure.planner import plan_structure
from tests.editorial_film_fixtures import ORCHARD, SEASIDE, Day, FilmJudge, film_source

MAY = (date(2030, 5, 1), date(2030, 5, 31))
PARTY = date(2030, 5, 2)
HIKE_FROM = date(2030, 5, 10)
# 75 moments over seven days, as the real hike held them.
HIKE = (8, 9, 7, 13, 14, 12, 12)


def _hash(asset_id: str) -> str:
    """Every frame its own picture, but the party's, which are one picture taken all day."""
    seen = "the party" if asset_id.startswith("d000") else asset_id
    return hashlib.sha256(seen.encode()).hexdigest()[:16]


def _hike_film(
    tmp_path, *, seconds: float, judge=None, starred=lambda _day, _moment: True, hike=HIKE
):
    days = [
        Day(PARTY, "Garden party", ORCHARD, moments=12, starred_moments=frozenset({0, 1, 2})),
        *(
            Day(
                HIKE_FROM + timedelta(days=n),
                f"Hike day {n + 1}",
                SEASIDE,
                moments=moments,
                starred_moments=frozenset(m for m in range(moments) if starred(n, m)),
            )
            for n, moments in enumerate(hike)
        ),
    ]
    source = film_source(
        tmp_path, days, seconds=seconds, span=MAY, moment_gap=timedelta(minutes=50)
    )
    ports = StructurePlannerPorts(
        judge=judge or NoModelJudge(),
        thumbnail_hash=_hash,
        rules=None if judge else RuleStructureReader(source),
    )
    return plan_structure(source, ports).plan


def _hike_shots(plan) -> list[dict]:
    return [c for c in plan["carriers"] if c["taken"][:10] != str(PARTY)]


def _days(shots: Sequence[dict]) -> Counter:
    return Counter(c["taken"][:10] for c in shots)


def _first_by_date(grant: int, hike: Sequence[int] = HIKE) -> int:
    """How many days the first ``grant`` moments by date reach, which is what the hike showed."""
    reached = 0
    while grant > 0 and reached < len(hike):
        grant -= hike[reached]
        reached += 1
    return reached


# -- a story held to its grant ----------------------------------------------------------------


def _reader() -> FilmJudge:
    return FilmJudge(weigh=lambda _row: "major")


@pytest.mark.parametrize("reader", [None, _reader], ids=["rules", "model"])
def test_a_hike_held_to_24_of_its_75_moments_shows_its_seven_days(tmp_path, reader):
    """The party repeats itself, so its slots go to the hike, which is then held to its grant."""
    plan = _hike_film(tmp_path, seconds=124, judge=reader and reader())

    [hike] = [e for e in plan["story"]["episodes"] if e["groups_offered"] == sum(HIKE)]
    assert 23 <= hike["granted"] <= 24
    assert _first_by_date(24) == 3
    assert len(_days(_hike_shots(plan))) == len(HIKE)
    assert len(plan["carriers"]) <= plan["story"]["slots"]


@pytest.mark.parametrize("seconds", [60, 90, 152])
def test_the_stars_at_the_end_of_a_hike_are_in_the_film(tmp_path, seconds):
    plan = _hike_film(tmp_path, seconds=seconds, starred=lambda day, _moment: day >= 3)

    shots = _hike_shots(plan)
    assert len(_days(shots)) == len(HIKE)
    # One shot for each day without a star; every other one is starred.
    assert sum(not c["favourite"] for c in shots) == 3


@pytest.mark.parametrize("seed", range(14))
def test_a_generated_hike_never_loses_a_starred_day_to_an_unstarred_shot(tmp_path, seed):
    dice = random.Random(seed)  # noqa: S311
    hike = [dice.randint(1, 13) for _ in range(dice.randint(5, 12))]
    odds = [dice.choice((0.0, 0.3, 1.0)) for _ in hike]
    marks = {(d, m): dice.random() < odds[d] for d, n in enumerate(hike) for m in range(n)}
    plan = _hike_film(
        tmp_path,
        seconds=dice.choice((45, 60, 90)),
        starred=lambda day, moment: marks[day, moment],
        hike=hike,
    )

    shots, slots = _hike_shots(plan), plan["story"]["slots"]
    [granted] = [e["granted"] for e in plan["story"]["episodes"] if e["day"] != str(PARTY)]
    assert len(plan["carriers"]) <= slots
    assert len(_days(shots)) >= min(_first_by_date(granted, hike), granted)
    starred_days = {
        str(HIKE_FROM + timedelta(days=d))
        for d in range(len(hike))
        if any(marks[d, m] for m in range(hike[d]))
    }
    if any(not c["favourite"] for c in shots):
        assert starred_days <= set(_days(shots))


def _moments(*per_day: int) -> list[DepictedChoice]:
    return [
        DepictedChoice(f"d{d}m{m}", "S", f"2030-05-{d + 1:02d}T{8 + m:02d}:00:00", "", f"d{d}m{m}")
        for d, count in enumerate(per_day)
        for m in range(count)
    ]


def test_a_day_shown_already_waits_behind_the_days_that_are_not():
    moments = _moments(3, 1, 1, 9)

    first = one_per_day_first([moments], 2, shown={"2030-05-01", "2030-05-04"})[:2]

    assert [c.key for c in first] == ["d1m0", "d2m0"]


def test_more_starred_days_than_shots_are_taken_evenly():
    order = one_per_day_first([_moments(*[2] * 9), _moments(*[0] * 9, 4)], 3)

    assert [c.taken[8:10] for c in order[:3]] == ["01", "05", "09"]
    assert len(order) == 22
    assert len({c.key for c in order}) == 22


def test_a_story_held_to_its_grant_is_held_in_a_film_that_caps_each_year():
    moments = _moments(5, 5)
    grants, by_part = allocate_partition_slots(
        [{"key": "S", "weight": "major"}],
        9,
        {"S": {"2029": moments[:5], "2030": moments[5:]}},
        limit=4,
        used={},
        most={"S": 6},
    )

    assert grants == {"S": 6}
    assert by_part == {"S": {"2029": 4, "2030": 2}}


# -- a film over its length -------------------------------------------------------------------


def _shot(asset: str, day: int, *, story="trip", weight="major", star=False, hour=10) -> dict:
    return {
        "asset_id": asset,
        "story_episode": story,
        "story_weight": weight,
        "taken": f"2030-07-{day:02d}T{hour:02d}:00:00",
        "seconds": 3.5,
        "kind": "still",
        "favourite": star,
    }


def _trimmed(film: list[dict], shots: int, **options) -> tuple[list[dict], list[dict]]:
    return trim_to_timing_budget(film, lambda _cut: shots * 3.5, 3.5, **options)


def _latest_first(film: list[dict], shots: int) -> list[dict]:
    """What the trim kept of one story when it dropped the latest shot first."""
    return sorted(film, key=lambda c: c["taken"])[:shots]


def test_a_sixteen_day_trip_over_its_length_keeps_its_last_days():
    trip = [_shot(f"d{d}s{n}", d, star=d > 11, hour=9 + n) for d in range(1, 17) for n in range(2)]

    kept, dropped = _trimmed(trip, 22)

    assert len(_days(_latest_first(trip, 22))) == 11
    assert len(_days(kept)) == 16
    assert len(dropped) == 10
    assert not any(c["favourite"] for c in dropped)


def test_days_leave_from_all_along_the_trip_when_each_has_one_shot():
    kept, _dropped = _trimmed([_shot(f"d{d}", d) for d in range(1, 17)], 11)

    days = [int(c["taken"][8:10]) for c in kept]
    assert (days[0], days[-1]) == (1, 16)
    assert max(b - a for a, b in zip(days, days[1:], strict=False)) == 2


def test_among_one_days_shots_the_one_closest_to_its_neighbours_leaves():
    film = [_shot("a", 1, hour=8), _shot("b", 1, hour=9), _shot("c", 1, hour=18), _shot("e", 2)]

    _kept, dropped = _trimmed(film, 3)

    assert [c["asset_id"] for c in dropped] == ["b"]


@pytest.mark.parametrize("seed", range(60))
def test_a_generated_trip_keeps_its_starred_days_and_no_fewer_days_than_before(seed):
    dice = random.Random(seed)  # noqa: S311
    stars_from = dice.choice((1, 6, 11, 40))
    trip = [
        _shot(f"d{d}s{n}", d, star=d >= stars_from and dice.random() < 0.7, hour=8 + n)
        for d in range(1, dice.randint(6, 17))
        for n in range(dice.randint(1, 4))
    ]
    shots = dice.randint(2, len(trip))

    kept, dropped = _trimmed(trip, shots)

    assert len(kept) == shots
    assert len(dropped) == len(trip) - shots
    assert len(_days(kept)) >= len(_days(_latest_first(trip, shots)))
    if shots == len(trip):
        assert kept == trip
    lost = set(_days(trip)) - set(_days(kept))
    if lost:
        assert max(_days(kept).values()) == 1  # no day emptied while another keeps several
    if any(not c["favourite"] for c in kept):
        assert not any(c["favourite"] and c["taken"][:10] in lost for c in trip)


@pytest.mark.parametrize("seed", range(20))
def test_an_unstarred_second_story_keeps_the_shots_its_weight_gives_it(seed):
    """Which story gives is decided as before; only which of its shots is not."""
    dice = random.Random(seed)  # noqa: S311
    film = [_shot(f"t{d}", d, star=dice.random() < 0.5) for d in range(1, 13)]
    film += [_shot(f"m{n}", 20 + n, story="weekend", weight="minor") for n in range(4)]

    kept, _dropped = _trimmed(film, dice.randint(4, 15))

    # The lighter story gives its extra shots first, then the trip gives its own.
    left = Counter(c["story_episode"] for c in kept)
    assert left["weekend"] == max(1, len(kept) - 12)


def test_a_day_keeps_its_only_shot_while_a_longer_one_has_company():
    """A story above its share gives its longest shot, but not a day's only one."""
    film = [
        _shot("long", 1) | {"seconds": 9.0, "start_time": 0.0, "speech_regions": [[0.0, 9.0]]},
        *(_shot(f"w{n}", 2, hour=9 + n) for n in range(3)),
        *(_shot(f"o{n}", 5 + n, story=f"outing{n}") for n in range(4)),
    ]

    _kept, dropped = trim_to_timing_budget(film, lambda _cut: 31.0, 3.5)

    assert [c["asset_id"] for c in dropped] == ["w1"]
