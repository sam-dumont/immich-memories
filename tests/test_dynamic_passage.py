"""A passage between two shots: where it may stand, and what pays for its time."""

from __future__ import annotations

import random
from dataclasses import replace

import pytest

from immich_memories.analysis.dynamic.fit import fit_units
from immich_memories.analysis.dynamic.timing import most_about_outing
from immich_memories.analysis.dynamic.units import (
    ABOUT_OUTING,
    PASSAGE,
    DynamicPlan,
    Need,
    Picture,
    Unit,
    plan_from,
    plan_record,
)
from tests.test_dynamic_fit import (
    BEAT,
    cut_of,
    faces,
    fit,
    group,
    join,
    only,
    shot,
    shown,
    total,
)


def passage(before: str | None, after: str | None, least=8, comfortable=10, **fields) -> Unit:
    needs = fields.pop("needs", (Need(0, least, comfortable),))
    return Unit(PASSAGE, (), "ride", needs=needs, beside=(before, after), **fields)


def order(film) -> list[str]:
    return [row.unit.key for row in film.sequence if row.unit.kind != "join"]


@pytest.mark.parametrize(
    ("beside", "place"), [((None, "p0"), 0), (("p3", "p4"), 4), (("p19", None), 20)]
)
def test_a_passage_stands_between_its_two_neighbours_and_moves_no_shot(beside, place):
    cut = cut_of()
    film = fit(cut, passage(*beside))

    assert only(film).seconds == pytest.approx(6.0)
    assert order(film)[place] == only(film).unit.key
    assert shown(film) == [shot.asset_id for shot in cut.shots]


def test_a_passage_comes_back_from_disk_as_it_was_planned():
    planned = passage("p3", None, options={"day": 2}, beats=8.0)
    record = plan_record(DynamicPlan((planned, passage(None, "p0")), 7, BEAT))

    assert plan_from(record).units == (planned, passage(None, "p0"))
    assert len({unit.key for unit in plan_from(record).units}) == 2


PAIR = {"slot": ("p3", "p4")}


@pytest.mark.parametrize(
    ("unit", "changed"),
    [
        (passage("p3", "p5"), {}),
        (passage("p4", "p3"), {}),
        (passage(None, "p4"), {}),
        (passage("p3", None), {}),
        (passage(None, None), {}),
        (passage("p3", "gone"), {}),
        (passage("p3", "p4"), {"p3": PAIR, "p4": PAIR}),
        (passage("p3", "p4"), {"p4": {"card": "location_1"}}),
        (passage("p3", "p4", needs=()), {}),
        (passage("p3", "p4", seconds=6.0), {}),
        (passage("p3", "p4", at="before", anchor="p4"), {}),
        (replace(passage("p3", "p4"), pictures=(Picture("p3"),)), {}),
        (replace(passage("p3", "p4"), beside=()), {}),
    ],
)
def test_a_passage_without_its_two_neighbours_side_by_side_is_left_out(unit, changed):
    film = fit(cut_of(**changed), unit)

    assert not film.effects
    assert film.left_out == 1
    assert not film.lengths


def test_a_passage_goes_when_the_photo_it_opens_into_is_lost():
    cut = cut_of()
    cut = replace(cut, shots=tuple(shot for shot in cut.shots if shot.asset_id != "p4"))

    film = fit(cut, passage("p3", "p4"), passage("p8", "p9"), departed=["p4"])

    assert [row.unit.beside for row in film.effects] == [("p8", "p9")]


def test_one_thing_stands_between_two_shots():
    film = fit(cut_of(allowed=95.0), passage("p3", "p4"), passage("p3", "p4", least=9))
    assert len(film.effects) == 1

    opening = fit(cut_of(allowed=95.0), passage(None, "p0"), faces("opening"))
    assert len(opening.effects) == 1

    joined = fit(cut_of(), passage("p3", "p4"), join("p3", "p4"), join("p4", "p5"))
    assert [row.unit.kind for row in joined.effects] == ["passage", "join"]


def test_a_passage_never_splits_a_group_but_stands_beside_one():
    wall = group("p3", "p4", "p5", least=20, comfortable=20)

    split = fit(cut_of(), wall, passage("p4", "p5"))
    assert [row.unit.kind for row in split.effects] == ["group"]
    first = fit(cut_of(), passage("p4", "p5"), wall)
    assert [row.unit.kind for row in first.effects] == ["passage"]
    beside = fit(cut_of(), wall, passage("p5", "p6"))
    assert [row.unit.kind for row in beside.effects] == ["group", "passage"]


def test_a_passage_ends_the_fade_it_replaces():
    """Both its sides are cuts: the seconds the two shots overlapped by come back."""
    fading = {f"p{n}": {"overlap_after": 0.5} for n in range(19)}
    cut = cut_of(**fading)
    film = fit(cut, passage("p3", "p4", least=5, comfortable=5))

    assert film.extra == pytest.approx(total(cut, film) + 0.5 - cut.seconds, abs=0.05)


# --- what pays for it ----------------------------------------------------------------------


def test_the_seconds_a_film_did_not_use_pay_for_a_passage_before_its_photos_do():
    cut = cut_of(10, allowed=60.0)
    film = fit(cut, passage("p3", "p4", 8, 10))

    assert film.extra == pytest.approx(6.0)
    # Nobody's photo got shorter for a map.
    assert not film.lengths
    assert total(cut, film) == pytest.approx(46.0)


@pytest.mark.parametrize("allowed", [40.0, 60.0, 90.0])
def test_a_film_with_maps_is_at_most_a_sixth_longer_however_much_it_left_free(allowed):
    cut = cut_of(10, allowed=allowed)
    film = fit(cut, *(passage(f"p{n}", f"p{n + 1}", 8, 10) for n in (1, 4, 7)))

    assert film.effects
    assert total(cut, film) <= 1.16 * cut.seconds + 0.1
    # What it can't pay for is a map less, never a shot.
    assert shown(film) == [shot.asset_id for shot in cut.shots]


def test_a_full_film_pays_with_its_photos_and_the_few_percent_it_may_grow():
    cut = cut_of(10, allowed=40.0)
    film = fit(cut, *(passage(f"p{n}", f"p{n + 1}", 8, 10) for n in (1, 4, 7)))

    assert film.lengths
    assert film.extra <= 0.16 * cut.seconds + 1e-6
    assert len(film.effects) < 3


@pytest.mark.parametrize("seed", range(200))
def test_no_mix_of_groups_shared_screens_and_passages_makes_a_film_more_than_a_sixth_longer(seed):
    rng = random.Random(seed)
    count = rng.randrange(12, 40)
    changed = {f"p{n}": {"moving": True} for n in rng.sample(range(count), count // 4)}
    first = rng.randrange(count - 1)
    pair = (f"p{first}", f"p{first + 1}")
    changed |= {key: changed.get(key, {}) | {"slot": pair} for key in pair}
    cut = cut_of(count, rng.choice((3.5, 3.8, 4.0)), **changed)
    # Up to 8% of the cut found no pictures.
    allowed = cut.seconds * rng.uniform(1.0, 1.08)
    cut = replace(cut, allowed_seconds=allowed)
    spots = rng.sample(range(count - 1), 6)
    groups = [
        group(f"p{n}", f"p{n + 1}", extra=[f"x{n}"], least=rng.uniform(8, 30), comfortable=40)
        for n in spots[:3]
    ]
    maps = [passage(f"p{n}", f"p{n + 1}", 21, 23.4) for n in spots[3:]]

    alone = fit(cut, *groups)
    film = fit(cut, *rng.sample([*groups, *maps], 6))

    # Counted from what is on screen, not asked of the code.
    needs = [row.least - cut.freed_seconds(row.shots) for row in alone.effects]
    for_one = max((need for need in needs if need <= cut.seconds * 0.16), default=0.0)
    assert total(cut, alone) <= cut.seconds + max(cut.seconds * 0.08, for_one) + 0.1
    assert total(cut, film) <= cut.seconds * 1.16 + 0.1


@pytest.mark.parametrize(("count", "most"), [(10, 60.0), (40, 80.0)])
def test_a_film_about_its_outing_may_run_a_minute_or_half_its_cut_longer(count, most):
    """Whichever is more, and only for what its units need: every shot keeps its time."""
    cut = cut_of(count, allowed=4.0 * count + 5)
    about = passage("p3", "p4", 20, 24, options={ABOUT_OUTING: most_about_outing(cut.seconds)})

    film = fit(cut, about, group("p6", "p7", extra=["x6"], least=30, comfortable=40))
    full = fit(cut, about, group("p6", "p7", extra=["x6"], least=30, comfortable=200))

    assert film.most_extra == pytest.approx(most)
    assert not film.lengths
    assert film.extra == pytest.approx(14.4 + 24 - 8)
    assert not full.lengths
    assert most - 0.6 <= full.extra <= most


def test_what_a_group_frees_in_a_film_about_its_outing_stretches_no_other_photo():
    about = passage("p1", "p2", 20, 24, options={ABOUT_OUTING: 60.0})
    film = fit(cut_of(10), about, group("p5", "p6", "p7", least=10, comfortable=12))

    assert len(film.effects) == 2
    assert not film.lengths


def test_unused_seconds_are_for_passages_only():
    big = group("p3", "p4", extra=[f"x{n}" for n in range(6)], least=60, comfortable=60)

    assert not fit(cut_of(10, allowed=90.0), big).effects
    # A passage beside it doesn't open them for the group either.
    both = fit(cut_of(10, allowed=90.0), passage("p7", "p8"), big)
    assert [row.unit.kind for row in both.effects] == ["passage"]


def test_a_cut_longer_than_it_was_allowed_has_nothing_unused():
    assert fit(cut_of(10, allowed=30.0)).most_extra == pytest.approx(3.2)


def test_the_kept_lengths_of_a_film_with_passages_are_played_again():
    cut = cut_of(10, allowed=44.0)
    first = fit(cut, passage("p3", "p4", 10, 14))
    stored = [row.unit for row in first.effects]

    again = fit_units(cut, stored, BEAT, lengths=first.lengths)

    assert again.lengths == first.lengths
    assert again.effects == first.effects


def test_an_effect_on_a_neighbour_stays_beside_a_passage():
    film = fit(cut_of(), passage("p3", "p4"), shot("p4", seconds=3.5))
    assert [row.unit.kind for row in film.effects] == ["passage", "shot"]
