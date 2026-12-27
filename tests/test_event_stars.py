"""A film about one event shows every starred picture, except the same picture twice."""

import hashlib
from datetime import date, timedelta

import numpy as np
import pytest

from immich_memories.analysis.film.contract import StructurePlannerPorts
from immich_memories.analysis.selection.repeat_exemptions import repeat_may_be_refused
from immich_memories.analysis.selection.unused_reasons import REPEAT
from immich_memories.analysis.stories.rule_reader import NoModelJudge, RuleStructureReader
from immich_memories.analysis.structure.planner import plan_structure
from immich_memories.planning.event_shots import own_pictures
from tests.editorial_film_fixtures import SEASIDE, Day, film_source
from tests.test_event_duration import LOOKS, MORNING, TITLES, _busy_spells, _length, _look, _photo


def _starred(photos):
    return [photo.model_copy(update={"is_favorite": True}) for photo in photos]


def _plan(tmp_path, *, looks, starred, product="album", pictures=4, scene=None):
    """Three spells two hours apart, each a few pictures seconds apart, all of one scene."""
    day = date(2030, 7, 6)
    captured = film_source(
        tmp_path,
        [Day(day, "A race by the road", SEASIDE, moments=3)],
        seconds=120.0,
        span=(day, day),
        product=product,
        home_base=False,
        pictures=pictures,
        picture_gap=timedelta(seconds=10),
        moment_gap=timedelta(hours=2),
    )
    for n, asset_id in enumerate(sorted(captured.assets)):
        captured.assets[asset_id].is_favorite = starred(asset_id)
        captured.assets[asset_id].thumbhash = looks[n % len(looks)]
    return plan_structure(
        captured,
        StructurePlannerPorts(
            judge=NoModelJudge(),
            thumbnail_hash=lambda a: hashlib.sha256(a.encode()).hexdigest()[:16],
            scene_print=scene or (lambda _asset: np.array([1.0, 0.0])),
            rules=RuleStructureReader(captured),
        ),
    ).plan


def _shown(plan):
    return [c["asset_id"] for c in plan["carriers"]]


@pytest.mark.parametrize("product", ["album", "special_day"])
def test_starred_pictures_of_one_scene_seconds_apart_are_all_shown(tmp_path, product):
    plan = _plan(tmp_path, looks=LOOKS, starred=lambda _a: True, product=product)

    assert len(_shown(plan)) == 12
    taken = [c["taken"] for c in plan["carriers"]]
    assert taken == sorted(taken)


def test_a_spell_shows_more_starred_pictures_than_it_would_without_stars(tmp_path):
    looks = [_look(value) for value in range(0, 61, 12)]

    plan = _plan(tmp_path, looks=looks, starred=lambda _a: True, pictures=6)

    assert len(_shown(plan)) == 18


def test_the_same_picture_starred_twice_is_shown_once(tmp_path):
    plan = _plan(tmp_path, looks=LOOKS[:1], starred=lambda _a: True)

    assert len(_shown(plan)) == 3


def test_a_starred_repeat_is_said_to_repeat_a_picture_of_the_film(tmp_path):
    plan = _plan(tmp_path, looks=LOOKS[:1], starred=lambda _a: True)

    assert set(plan["left_out"].values()) == {REPEAT}


def test_the_same_picture_is_not_added_again_when_only_its_look_says_so(tmp_path):
    def unlike(asset_id):
        return np.eye(64)[int(hashlib.sha256(asset_id.encode()).hexdigest(), 16) % 64]

    plan = _plan(tmp_path, looks=LOOKS[:1], starred=lambda _a: True, pictures=6, scene=unlike)

    assert len(_shown(plan)) == 3


def test_pictures_without_a_star_still_fold_into_one_scene(tmp_path):
    plan = _plan(tmp_path, looks=LOOKS, starred=lambda _a: False)

    assert len(_shown(plan)) == 3


def test_a_trip_folds_its_starred_twins_as_before(tmp_path):
    seen = _plan(tmp_path / "a", looks=LOOKS, starred=lambda _a: True, product="trip")
    blind = _plan(tmp_path / "b", looks=[None], starred=lambda _a: True, product="trip")

    assert _shown(seen) == _shown(blind)
    assert len(_shown(seen)) <= 3


def test_a_view_starred_again_later_is_another_picture():
    look = _look(30)
    soon, later = MORNING + timedelta(seconds=200), MORNING + timedelta(minutes=30)

    assert own_pictures([(MORNING, look), (soon, look), (later, look)]) == [0, 0, 2]


def test_a_repeat_is_measured_from_the_picture_that_stays():
    look = _look(30)
    taken = [MORNING + timedelta(seconds=200 * n) for n in range(3)]

    assert own_pictures([(at, look) for at in taken]) == [0, 0, 2]


def test_a_starred_picture_nobody_can_compare_is_its_own():
    assert own_pictures([(MORNING, None), (MORNING, None), (MORNING, _look(30))]) == [0, 1, 2]


def test_two_stars_are_a_repeat_only_when_they_are_one_picture():
    def star(own):
        return {"favourite": True, "own_picture": own}

    assert not repeat_may_be_refused(star("a"), star("b"))
    assert repeat_may_be_refused(star("a"), star("a"))
    # A film that isn't about one event marks nothing, and its rule stays.
    assert repeat_may_be_refused({"favourite": True}, {"favourite": True})


def test_the_length_counts_every_starred_picture_at_its_full_hold():
    photos = _busy_spells(3, every=timedelta(minutes=20))

    # Twelve in one busy hour: past the eight an hour holds without a star, at 4 s each.
    assert _length(_starred(photos)).capacity_seconds == 12 * 4.0 + TITLES
    assert _length(photos).capacity_seconds == 8 * 3.5 + TITLES


def test_the_length_counts_the_same_starred_picture_once():
    photos = [_photo(n, MORNING + timedelta(seconds=n), _look(30)) for n in range(6)]

    assert _length(_starred(photos)).capacity_seconds == 4.0 + TITLES


def test_starred_pictures_never_take_an_event_past_three_minutes():
    assert _length(_starred(_busy_spells(20, every=timedelta(minutes=20)))).seconds == 180
