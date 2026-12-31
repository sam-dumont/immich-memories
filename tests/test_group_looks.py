"""Every effect of a film looks different from the last, and the same film looks the same."""

from __future__ import annotations

from itertools import pairwise

from immich_memories.analysis.dynamic.group_looks import Looks

LEANS = {"mosaic": True, "carousel": True, "wall": False}


def _film(seed: int, kinds: str = "mosaic wall mosaic carousel wall mosaic mosaic") -> list:
    looks = Looks(seed)
    return [
        (kind, looks.look(kind, place, leans=LEANS[kind]))
        for place, kind in enumerate(kinds.split())
    ]


def test_the_same_seed_gives_the_same_looks_and_another_one_others():
    assert _film(4) == _film(4)
    assert len({str(_film(seed)) for seed in range(20)}) == 20


def test_two_of_a_kind_never_go_the_same_way_in_a_row():
    for seed in range(20):
        film = _film(seed)
        for kind in LEANS:
            own = [look for name, look in film if name == kind]
            assert all(a["way"] == -b["way"] for a, b in pairwise(own))


def test_two_effects_in_a_row_never_lean_the_same_way_whatever_their_kinds():
    for seed in range(20):
        film = _film(seed, "mosaic carousel mosaic wall carousel carousel mosaic")
        for (_, a), (_, b) in pairwise(film):
            assert "lean" not in a or "lean" not in b or a["lean"] * b["lean"] < 0


def test_two_of_a_kind_lean_opposite_ways_across_effects_that_stand_straight():
    for seed in range(20):
        tilts = [look["lean"] for _, look in _film(seed, "mosaic wall mosaic wall mosaic")[::2]]
        assert all(a * b < 0 for a, b in pairwise(tilts))


def test_no_lean_comes_twice_and_each_is_a_share_of_what_the_form_may():
    for seed in range(20):
        shares = [abs(look["lean"]) for _, look in _film(seed) if "lean" in look]
        assert len(set(shares)) == len(shares)
        assert all(0 <= share <= 1 for share in shares)


def test_a_film_has_forms_that_nearly_stand_straight_and_forms_that_lean_a_lot():
    for seed in range(20):
        leans = [look["lean"] for _, look in _film(seed, " ".join(["mosaic", "carousel"] * 3))]
        assert min(map(abs, leans)) < 0.3 and max(map(abs, leans)) > 0.7
        assert min(leans) < 0 < max(leans) and max(leans) - min(leans) > 0.8


def test_a_kind_that_does_not_lean_says_nothing_about_it():
    assert "lean" not in dict(_film(1))["wall"]


def test_an_effect_keeps_its_own_seed_whatever_the_others_are():
    a, b = Looks(9), Looks(9)
    a.look("wall", 0)
    a.look("mosaic", 1, leans=True)
    assert a.look("wall", 5)["seed"] == b.look("wall", 5)["seed"]
