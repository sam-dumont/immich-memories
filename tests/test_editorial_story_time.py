"""A story's weight governs its share of the film's time, not only its number of shots.

A month film gave one weekend three shots of fourteen, a fair count, but they were three
talking videos and took half of the film. The fit then cut two shots of a six-day trip to make
room: it looked at weights and dates, never at who was using the time.
"""

from __future__ import annotations

import hashlib
import random
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from immich_memories.analysis.clips.budget import MIN_CARRIER_SECONDS
from immich_memories.analysis.clips.speech import resolve_speech_cuts
from immich_memories.analysis.clips.video_windows import (
    LAST_CUT,
    LastCut,
    grow_holds,
)
from immich_memories.analysis.clips.window_placing import place_windows
from immich_memories.analysis.film.contract import StructurePlannerPorts
from immich_memories.analysis.selection.story_time import StoryTime
from immich_memories.analysis.selection.trim import trim_to_timing_budget
from immich_memories.analysis.stories.rule_reader import NoModelJudge, RuleStructureReader
from immich_memories.analysis.structure.planner import plan_structure
from immich_memories.analysis.structure.record import shave_content_duration
from immich_memories.analysis.structure.story_recuts import shorter_cuts
from immich_memories.analysis.structure.video_parts import VideoParts
from immich_memories.api.models import AssetType
from immich_memories.processing.editorial_timing import build_editorial_timing_policy
from tests.editorial_film_fixtures import SEASIDE, Day, film_source, trip_days

JULY = (date(2030, 7, 1), date(2030, 7, 31))
VILLAGE = (45.3, 5.4, "Old Village", "Homeland")
# One talk that runs on, then a short complete line: the shorter cut a clip can still play.
LONG_TALK = ((0.0, 9.4), (14.0, 17.5))
NO_TALK: tuple[tuple[float, float], ...] = ()


@dataclass(frozen=True)
class Month:
    """A generated month: which days are filmed as videos, and what is said in them."""

    days: list[Day]
    video_days: frozenset[date] = frozenset()
    talk: tuple[tuple[float, float], ...] = NO_TALK
    seconds: float = 60


def _hash(asset_id: str) -> str:
    return hashlib.sha256(asset_id.encode()).hexdigest()[:16]


def plan_month(tmp_path, month: Month) -> dict:
    """The film the no-model planner cuts, with the production window, speech and timing rules."""
    source = film_source(tmp_path, month.days, seconds=month.seconds, span=JULY, pictures=2)
    source.config.title_screens.enabled = False
    for index, asset in enumerate(source.assets.values()):
        if asset.local_taken_at.date() in month.video_days:
            asset.type = AssetType.VIDEO
            asset.duration_seconds = 30.0
            asset.original_file_name = f"VID_{index:04d}.MP4"
    timing = build_editorial_timing_policy(
        config=source.config,
        target_seconds=month.seconds,
        memory_type=source.case.product,
        transition="cut",
    )
    heard = SimpleNamespace(activity=(), loudness=(), speech=month.talk, obstructed=())
    source = replace(source, render_timing=timing)
    ports = StructurePlannerPorts(
        judge=NoModelJudge(),
        thumbnail_hash=_hash,
        rules=RuleStructureReader(source),
        resolve_windows=lambda cs: place_windows(cs, lambda _asset, _hold: heard),
        resolve_speech=lambda cs: resolve_speech_cuts(cs, lambda _asset: month.talk, buffer=0.0),
    )
    return plan_structure(source, ports).plan


def story_seconds(plan) -> dict[str, float]:
    held: dict[str, float] = {}
    for shot in plan["carriers"]:
        held[shot["story_episode"]] = held.get(shot["story_episode"], 0.0) + shot["seconds"]
    return held


def story_shots(plan) -> Counter:
    return Counter(shot["story_episode"] for shot in plan["carriers"])


def _story_on(plan, days: Sequence[date]) -> str:
    wanted = {day.isoformat() for day in days}
    [(story, _shots)] = Counter(
        shot["story_episode"] for shot in plan["carriers"] if shot["taken"][:10] in wanted
    ).most_common(1)
    return story


def _far(n: int) -> tuple[float, float, str, str]:
    return (45.0 + 0.2 * n, 5.0, f"Town {n}", "Homeland")


WEEKEND = (date(2030, 7, 5), date(2030, 7, 6))
TRIP = tuple(date(2030, 7, 20) + timedelta(days=n) for n in range(6))


def busy_july(*, talk=LONG_TALK, starred_weekend=False, seconds: float = 60) -> Month:
    """A filmed weekend, a six-day trip of stills and small days between them."""
    small = [Day(date(2030, 7, d), f"Outing {d}", _far(d), starred=True) for d in (1, 9, 12, 15)]
    weekend = [
        Day(day, "Village weekend", VILLAGE, moments=3, starred=starred_weekend) for day in WEEKEND
    ]
    return Month(
        [*small[:1], *weekend, *small[1:], *trip_days(TRIP[0], 6, where=SEASIDE, moments=5)],
        video_days=frozenset(WEEKEND),
        talk=talk,
        seconds=seconds,
    )


def _budget(plan) -> float:
    return plan["duration_realization"]["content_budget_seconds"]


# -- whole films ------------------------------------------------------------------------------


@pytest.mark.parametrize("seconds", [45, 60, 90])
@pytest.mark.parametrize("starred", [False, True], ids=["unstarred", "starred"])
def test_a_talking_weekend_takes_its_share_of_the_month_and_the_trip_keeps_its_shots(
    tmp_path, seconds, starred
):
    month = busy_july(starred_weekend=starred, seconds=seconds)
    plan = plan_month(tmp_path, month)

    held, shots = story_seconds(plan), story_shots(plan)
    weekend, trip = _story_on(plan, WEEKEND), _story_on(plan, TRIP)
    fair = shots[weekend] / sum(shots.values()) * sum(held.values())
    # A video still outlasts a still, so its story may run a little past an even split.
    assert held[weekend] < fair + 2 * MIN_CARRIER_SECONDS
    assert shots[weekend] >= 2  # its videos stay, on a shorter line of their own
    assert shots[trip] >= 4
    # The film keeps its length: what the weekend gives goes to shots that were cut before.
    assert sum(held.values()) >= 0.95 * _budget(plan)


def test_a_shorter_cut_is_a_whole_sentence_of_the_clip(tmp_path):
    plan = plan_month(tmp_path, busy_july(starred_weekend=True))

    videos = [shot for shot in plan["carriers"] if shot["kind"] == "video"]
    assert videos
    for shot in videos:
        start, end = shot["start_time"], shot["end_time"]
        assert not any(
            left < start < right or left < end < right for left, right in shot["speech_regions"]
        )
        assert any(left >= start and right <= end for left, right in shot["speech_regions"])


def test_a_period_that_is_one_event_is_still_about_it(tmp_path):
    month = Month(
        [Day(day, "Village weekend", VILLAGE, moments=6) for day in WEEKEND],
        video_days=frozenset(WEEKEND),
        talk=LONG_TALK,
    )
    plan = plan_month(tmp_path, month)

    assert len(story_seconds(plan)) == 1
    assert sum(story_seconds(plan).values()) >= 0.85 * _budget(plan)
    assert any(shot["seconds"] > 9 for shot in plan["carriers"])


def generated_month(seed: int) -> Month:
    """A month of random outings, some filmed, some of them talking, and maybe a trip."""
    dice = random.Random(seed)  # noqa: S311
    days, filmed = [], set()
    for at in range(1, 18, dice.choice((2, 3))):
        day = date(2030, 7, at)
        days.append(
            Day(
                day,
                f"Outing {at}",
                _far(at),
                moments=dice.randint(1, 5),
                starred=dice.random() < 0.6,
            )
        )
        if dice.random() < 0.4:
            filmed.add(day)
    if dice.random() < 0.6:
        days.extend(trip_days(TRIP[0], dice.randint(3, 6), moments=dice.randint(1, 5)))
    talk = dice.choice((NO_TALK, LONG_TALK, ((1.0, 7.0), (9.0, 13.5)), ((0.0, 5.0),)))
    return Month(days, frozenset(filmed), talk, dice.choice((45, 60, 90)))


@pytest.mark.parametrize("seed", range(16))
def test_no_story_of_a_full_generated_month_runs_two_shots_past_its_share(tmp_path, seed):
    plan = plan_month(tmp_path, generated_month(seed))

    held, total = story_seconds(plan), sum(story_seconds(plan).values())
    assert total <= _budget(plan) + 1e-6
    if total < 0.95 * _budget(plan):
        return  # short of material: nobody else could use the time
    excess = StoryTime.of(plan["carriers"]).excess(plan["carriers"])
    shots = story_shots(plan)
    over = {s: (shots[s], held[s], e) for s, e in excess.items() if shots[s] > 1}
    assert all(e < 2 * MIN_CARRIER_SECONDS for _n, _s, e in over.values()), over


# -- who pays ---------------------------------------------------------------------------------


def _shot(asset, story, seconds, *, weight="minor", day=1, kind="still", talk=None, **extra):
    row = {
        "asset_id": asset,
        "story_episode": story,
        "story_weight": weight,
        "taken": f"2030-07-{day:02d}T10:00:00",
        "seconds": seconds,
        "kind": kind,
        "favourite": False,
    }
    return row | ({"start_time": 0.0, "speech_regions": [[0.0, talk]]} if talk else {}) | extra


def _weekend_and_trip(**weekend):
    return [
        *(
            _shot(
                f"w{n}",
                "weekend",
                9.0,
                weight="major",
                kind="video",
                talk=9.0,
                day=5 + n,
                **weekend,
            )
            for n in range(3)
        ),
        *(_shot(f"t{n}", "trip", 4.0, day=20 + n) for n in range(4)),
        *(_shot(f"o{n}", f"outing{n}", 4.0, day=10 + n) for n in range(3)),
    ]


def test_the_trim_takes_from_the_story_using_the_time_not_the_lighter_one():
    kept, dropped = trim_to_timing_budget(_weekend_and_trip(), lambda _cut: 43.0, 3.5)

    assert [c["asset_id"] for c in dropped] == ["w1"]  # the middle day, not the last
    assert sum(c["story_episode"] == "trip" for c in kept) == 4


def test_a_story_over_its_share_gives_up_an_unstarred_shot_and_keeps_its_only_video():
    film = _weekend_and_trip()
    film[2]["favourite"] = True
    film[1]["favourite"] = True
    _kept, dropped = trim_to_timing_budget(film, lambda _cut: 43.0, 3.5)
    assert [c["asset_id"] for c in dropped] == ["w0"]

    film = [
        _shot("talk", "weekend", 12.0, kind="video", talk=12.0),
        *(_shot(f"w{n}", "weekend", 4.0, day=2 + n) for n in range(2)),
        *(_shot(f"o{n}", f"outing{n}", 4.0, day=10 + n) for n in range(6)),
    ]
    _kept, dropped = trim_to_timing_budget(film, lambda _cut: 37.0, 3.5)
    assert [c["asset_id"] for c in dropped] == ["w0"]


def test_a_favourite_stays_while_a_shot_nothing_vouches_for_is_in_the_film():
    film = _weekend_and_trip(favourite=True)
    _kept, dropped = trim_to_timing_budget(
        film, lambda _cut: 43.0, 3.5, vouched=lambda c: c["favourite"]
    )
    assert dropped
    assert not any(c["favourite"] for c in dropped)


def test_a_balanced_film_is_trimmed_by_weight_as_ever():
    film = [
        *(_shot(f"d{n}", "big", 4.0, weight="dominant", day=1 + n) for n in range(6)),
        *(_shot(f"m{n}", "small", 4.0, day=10 + n) for n in range(3)),
        _shot("g", "glance", 4.0, weight="glimpse", day=20),
    ]
    _kept, dropped = trim_to_timing_budget(film, lambda _cut: 5 * 3.5, 3.5)
    assert [c["asset_id"] for c in dropped] == ["g", "m1", "m0", "d4", "d2"]


def test_the_shave_shortens_the_story_furthest_above_its_share():
    film = [
        *(_shot(f"w{n}", "weekend", 6.0, kind="video") for n in range(3)),
        _shot("solo", "outing", 6.5, kind="video"),
        *(_shot(f"t{n}", "trip", 4.0) for n in range(3)),
    ]
    shave_content_duration(film, 35.5)

    held = {c["asset_id"]: c["seconds"] for c in film}
    assert held["solo"] == 6.5
    assert sum(held[f"w{n}"] for n in range(3)) == pytest.approx(17.0)
    assert {held[f"t{n}"] for n in range(3)} == {4.0}


def test_spare_time_goes_first_to_the_stories_below_their_share():
    film = [
        *(_shot(f"w{n}", "weekend", 6.0, kind="video", raw_seconds=30.0) for n in range(3)),
        _shot("sea", "trip", 6.0, kind="video", raw_seconds=30.0),
        *(_shot(f"t{n}", "trip", 4.0) for n in range(3)),
    ]
    shares = StoryTime.of(film)

    grown = {
        c["asset_id"]: c["seconds"]
        for c in grow_holds(film, 6.0, story_room=shares.room(film, 6.0))
    }
    assert grown["sea"] == pytest.approx(12.0)
    assert grown["w0"] == 6.0
    # What no story below its share can use still fills the film.
    long = grow_holds(film, 12.0, story_room=shares.room(film, 12.0))
    assert sum(c["seconds"] for c in long) == pytest.approx(36.0 + 12.0)


TALK = [[0.0, 8.4], [12.0, 16.0]]


def _recut(film, budget):
    """The film after its shorter cuts, and how many shots the trim leaves it."""
    facts = _facts()

    def kept(cut):
        return len(trim_to_timing_budget(cut, lambda _cut: budget, 3.5)[0])

    cut = shorter_cuts(
        film,
        VideoParts(
            frozenset(c["asset_id"] for c in film if c["kind"] == "video"),
            lambda cs: place_windows(cs, lambda _asset, _hold: facts),
            lambda cs: resolve_speech_cuts(cs, lambda _asset: TALK, buffer=0.0),
        ),
        StoryTime.of(film),
        content_budget=budget,
        screen_seconds=lambda cs: sum(c["seconds"] for c in cs),
        floor_for_stills=3.5,
        shots_kept=kept,
    )
    return cut, kept(cut), kept(film)


def _talker(asset, story, **extra):
    row = _shot(asset, story, 8.4, kind="video", talk=8.4, raw_seconds=30.0, **extra)
    return row | {"speech_regions": TALK}


def test_a_sentence_stays_whole_while_the_film_can_be_shaved_to_its_length():
    # 62.4 s for 62: a real month cut the sentence and nobody gained a shot.
    film = [
        _talker("v", "outing"),
        _shot("s", "outing", 4.0, day=2),
        *(_shot(f"o{n}", f"day{n}", 4.0, day=3 + n) for n in range(12)),
        _shot("last", "end", 2.0, day=30),
    ]
    assert sum(c["seconds"] for c in film) == pytest.approx(62.4)
    assert _recut(film, 62.0)[0] == film


def test_a_shorter_cut_stands_only_when_it_saves_a_shot():
    film = [
        *(_talker(f"v{n}", "outing", day=1 + n) for n in range(2)),
        *(_shot(f"o{n}", f"day{n}", 3.5, day=5 + n) for n in range(6)),
    ]
    cut, after, before = _recut(film, 33.0)
    assert (before, after) == (7, 8)
    assert [c["asset_id"] for c in cut] == [c["asset_id"] for c in film]

    # Too short a film for either cut to keep one more of them: the sentences stay.
    same, after, before = _recut(film[:2], 5.0)
    assert after == before
    assert same == film[:2]


@pytest.mark.parametrize("over", [0.4, 3.3, 3.6, 4.5])
def test_a_starred_shot_of_a_story_below_its_share_goes_after_unstarred_ones_above(over):
    """A real month dropped two starred shots of the story furthest below its share: the story
    above was 3.3 s over, and only 3.5 s counted."""

    def film(talk):
        return [
            _shot("p0", "party", talk, weight="major", kind="video", talk=talk),
            *(_shot(f"p{n}", "party", 3.5, weight="major", day=1 + n) for n in range(1, 4)),
            *(_shot(f"t{n}", "trip", 3.5, day=20 + n, favourite=True) for n in range(5)),
        ]

    # The talk that puts the party exactly `over` seconds above its four ninths of the film.
    talk = 3.5 + over * 9 / 5
    cut = film(talk)
    assert StoryTime.of(cut).excess(cut)["party"] == pytest.approx(over)

    for budget in (sum(c["seconds"] for c in cut) - 0.1, sum(c["seconds"] for c in cut) - 3.4):
        _kept, dropped = trim_to_timing_budget(cut, lambda _cut, b=budget: b, 3.5)
        assert dropped
        assert not any(c["favourite"] for c in dropped)


# -- the shorter cut --------------------------------------------------------------------------


def _again(facts, *, regions, hold=4.0, last=(0.0, 9.0), raw=30.0):
    row = _shot("v", "s", hold, kind="video", raw_seconds=raw)
    asked = row | {LAST_CUT: LastCut(*last, regions)}
    [placed] = place_windows([asked], lambda _asset, _hold: facts)
    return placed.get("start_time")


def _facts(*, activity=(), loudness=()):
    return SimpleNamespace(activity=activity, loudness=loudness, speech=(), obstructed=())


def test_a_shorter_cut_opens_on_the_clips_shorter_sentence():
    assert _again(_facts(), regions=[[0.0, 9.0], [14.2, 18.0]]) == 14.2


def test_a_clip_with_one_long_talk_and_nothing_else_has_no_shorter_cut():
    assert _again(_facts(), regions=[[0.0, 9.0]]) is None
    assert _again(_facts(), regions=[[0.0, 11.0]], raw=11.0) is None


def test_a_full_sentence_never_gives_way_to_a_window_with_a_stray_word():
    # 8.4 s of talk, and later a word of 1.1 s: a real month played the word.
    talk = [[2.0, 10.4], [15.0, 16.1]]
    assert _again(_facts(), regions=talk, hold=3.5, last=(2.0, 8.4)) is None
    # Nor when the picture moves around that word, or moves less than it did under the talk.
    moves = [(t / 2, 9.0 if 28 <= t < 34 else 1.0) for t in range(60)]
    start = _again(_facts(activity=moves), regions=talk, hold=3.5, last=(2.0, 8.4))
    assert start is None or start >= 16.1 or start + 3.5 <= 15.0
    calmer = [(t / 2, {8: 9.0, 9: 9.0, 44: 4.0}.get(t, 0.1)) for t in range(60)]
    assert _again(_facts(activity=calmer), regions=talk, hold=3.5, last=(2.0, 8.4)) is None


def test_the_shortest_full_sentence_is_the_shorter_cut():
    talk = [[0.0, 9.0], [11.0, 18.0], [20.0, 24.0]]
    assert _again(_facts(), regions=talk) == 20.0


def test_a_gesture_or_a_cheer_outside_the_talk_makes_a_shorter_cut():
    moves = [(t / 2, 9.0 if 40 <= t < 44 else 1.0) for t in range(60)]
    start = _again(_facts(activity=moves), regions=[[0.0, 9.0]])
    assert start is not None
    assert start <= 20.0 < 22.0 <= start + 4.0

    sound = [(t / 2, -10.0 if t == 50 else -40.0) for t in range(60)]
    start = _again(_facts(loudness=sound), regions=[[0.0, 9.0]])
    assert start is not None
    assert start <= 25.0 < start + 4.0
