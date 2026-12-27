"""Slots the duplicate review empties go to frames of the event the film has not shown."""

import hashlib
from collections import Counter
from datetime import UTC, date, datetime, timedelta

import numpy as np
import pytest

from immich_memories.analysis.film.contract import StructurePlannerPorts
from immich_memories.analysis.film.intent import build_editorial_intent
from immich_memories.analysis.stories.rule_reader import NoModelJudge, RuleStructureReader
from immich_memories.analysis.structure.freed_slots import further_frames
from immich_memories.analysis.structure.planner import plan_structure
from immich_memories.timeperiod import DateRange
from tests.editorial_film_fixtures import SEASIDE, Day, film_source

MOMENTS = 5


def _favourite(day: int, moment: int) -> str:
    return f"d{day:03d}-m{moment}-p1"


def _two_race_days(
    tmp_path,
    *,
    seconds,
    twins=0,
    one_scene=False,
    one_spare=False,
    product="album",
    moments=MOMENTS,
    pictures=3,
    starred=True,
):
    """Two days of a few moments two hours apart, each moment's second picture ``starred``.

    The second day's first ``twins`` favourites show the scene of the first day's: near-identical
    favourites on consecutive days are one moment, so one of each pair leaves the film. With
    ``one_spare`` the pictures without a star are all one view.
    """
    days = [
        Day(date(2030, 7, 6 + n), "A race by the road", SEASIDE, moments=moments) for n in (0, 1)
    ]
    captured = film_source(
        tmp_path,
        days,
        seconds=seconds,
        span=(date(2030, 7, 6), date(2030, 7, 7)),
        product=product,
        home_base=False,
        pictures=pictures,
        picture_gap=timedelta(minutes=6),
    )
    ids = sorted(captured.assets)
    for day in (0, 1):
        for moment in range(moments):
            captured.assets[_favourite(day, moment)].is_favorite = starred
    prints = {
        asset: np.eye(len(ids))[0 if (one_scene or one_spare) and not asset.endswith("p1") else n]
        for n, asset in enumerate(ids)
    }
    prints |= {_favourite(1, m): prints[_favourite(0, m)] for m in range(twins)}
    if one_scene:
        prints |= {_favourite(day, m): prints[ids[0]] for day in (0, 1) for m in range(MOMENTS)}
    return plan_structure(
        captured,
        StructurePlannerPorts(
            judge=NoModelJudge(),
            thumbnail_hash=lambda a: hashlib.sha256(
                ("spare" if one_spare and not a.endswith("p1") else a).encode()
            ).hexdigest()[:16],
            scene_print=prints.get,
            rules=RuleStructureReader(captured),
        ),
    ).plan


def test_slots_a_twin_left_go_to_frames_the_film_has_not_shown(tmp_path):
    plan = _two_race_days(tmp_path, seconds=60, twins=3, product="trip")

    shown = [c["asset_id"] for c in plan["carriers"]]
    removals = plan["final_duplicate_review"]["removals"]
    assert len(removals) == 3
    # Ten favourites, three of them twins, leave seven shots. The film holds ten again, whichever
    # pass found the others, and a removal only names a picture without a star that is in it.
    assert len(shown) >= 10
    named = [row["replacement"] for row in removals if "replacement" in row]
    assert named
    assert len(set(named)) == len(named)
    starred = {_favourite(day, moment) for day in (0, 1) for moment in range(MOMENTS)}
    assert set(named) <= set(shown) - starred
    assert not {row["asset_id"] for row in removals} & set(shown)
    # The slots spread over the event instead of piling on its first moment.
    assert max(Counter(c["moment"] for c in plan["carriers"]).values()) == 2
    assert [c["taken"] for c in plan["carriers"]] == sorted(c["taken"] for c in plan["carriers"])


def test_a_film_about_one_event_is_refilled_up_to_its_length(tmp_path):
    """Two repeats without a star leave twelve shots. That is within 15% of the length, where
    another film stops, but an event has room for one more."""
    plan = _two_race_days(tmp_path, seconds=56, twins=2, moments=4, pictures=2, starred=False)

    removals = plan["final_duplicate_review"]["removals"]
    assert len(removals) == 2
    assert sum("replacement" in row for row in removals) == 1
    assert len(plan["carriers"]) == 13


@pytest.mark.parametrize("product", ["trip", "monthly_highlights"])
def test_another_film_is_refilled_to_85_percent_of_its_length(tmp_path, product):
    plan = _two_race_days(tmp_path, seconds=60, twins=5, product=product)

    assert len(plan["carriers"]) == 12


def test_a_film_with_too_few_good_pictures_stays_short(tmp_path):
    """Five favourites and one more view are all there is to show, whatever the length."""
    plan = _two_race_days(tmp_path, seconds=60, twins=5, one_spare=True, product="trip")

    gone = {row["asset_id"] for row in plan["final_duplicate_review"]["removals"]}
    assert {_favourite(1, moment) for moment in range(MOMENTS)} <= gone
    assert len(plan["carriers"]) == 6


def test_a_film_near_its_length_is_not_refilled(tmp_path):
    plan = _two_race_days(tmp_path, seconds=36, twins=3, product="trip")

    removals = plan["final_duplicate_review"]["removals"]
    assert removals
    assert not any("replacement" in row for row in removals)


def test_no_repeat_comes_back_to_fill_the_time(tmp_path):
    """The length is a ceiling: when each day is one scene, the film goes short."""
    plan = _two_race_days(tmp_path, seconds=60, one_scene=True, product="trip")

    gone = {row["asset_id"] for row in plan["cut_carriers"]}
    assert plan["final_duplicate_review"]["removals"]
    assert not gone & {c["asset_id"] for c in plan["carriers"]}


@pytest.mark.parametrize("seconds", [45, 60])
def test_a_film_that_lost_nothing_is_left_as_it_is(tmp_path, seconds):
    plan = _two_race_days(tmp_path, seconds=seconds)

    assert plan["final_duplicate_review"]["removals"] == []


def test_a_person_film_goes_short_instead():
    """It never shows a second frame of a moment, so nothing is offered for an empty slot."""
    span = (DateRange(datetime(2030, 7, 6, tzinfo=UTC), datetime(2030, 7, 7, tzinfo=UTC)),)
    intent = build_editorial_intent("person_spotlight", span, brief="Riley", people=("Riley",))
    # WHY: the selection, the material and the wall are never read for this film.
    frames = further_frames(intent, *[None] * 4)  # type: ignore[arg-type]

    assert frames({"story_episode": "a-day", "taken": "2030-07-06T09:00:00"}) == []
