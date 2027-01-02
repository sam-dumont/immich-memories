"""The plan never promises a group with a picture that has no place in it: it shows another one, or
another kind of group."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import datetime, timedelta

import pytest

from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.cut import CutShot, SettledCut
from immich_memories.analysis.dynamic.fit import fit_units
from immich_memories.analysis.dynamic.group_places import shown_rows, without_a_place
from immich_memories.analysis.dynamic.many_pictures import ManyPictures
from immich_memories.analysis.dynamic.passages import group_again, themed_passages
from immich_memories.analysis.dynamic.render_budget import RenderBudget
from immich_memories.analysis.dynamic.step import production_step
from immich_memories.analysis.dynamic.units import Unit
from immich_memories.analysis.facts.subject_framing import FaceBox
from immich_memories.analysis.structure.group_material import (
    ExtraPicture,
    FilmPhoto,
    GroupMaterial,
    GroupScreen,
    Theme,
)
from immich_memories.config.loader import Config
from immich_memories.processing.group_grids import CAROUSEL, INSET, LARGE, MOSAIC, WIDE
from immich_memories.processing.group_scene import ScenePicture
from immich_memories.processing.memory_budget import MemoryBudget
from tests.render_workers import with_worker

_START = datetime(2030, 5, 1, 12)
_CANVAS = {"landscape": (1920, 1080), "portrait": (1080, 1920), "square": (1080, 1080)}
# Somebody at each end of the picture: no narrower part of it shows both.
_AT_BOTH_ENDS = tuple(
    FaceBox(x, y, x + 0.08, y + 0.1, named=False) for x, y in ((0.01, 0.02), (0.9, 0.87))
)
_KIND = Callable[[int], bool]


def _pairs(tmp_path, *, orientation="landscape", shape=0.75, faces=(), level="medium", worker=()):
    canvas = _CANVAS[orientation]
    film = FilmContext(tmp_path, "day", (), orientation=orientation, canvas=canvas)
    config = Config(effects={"level": level}, hardware={"enabled": False})
    if worker:
        with_worker(config, worker)
    step = production_step(config, film)
    screen = GroupScreen(canvas, lambda *_: ScenePicture(shape, faces))
    step = replace(step, material=GroupMaterial(screen=screen))
    slot = ("early", "lead")
    pair = (
        CutShot("early", 4, slot=slot, facts={"partner_of": "lead"}),
        CutShot("lead", 4, slot=slot, favourite=True),
    )
    clips = (CutShot(f"video-{n}", 4, moving=True) for n in range(5))
    cut = SettledCut((*pair, *clips), 5, allowed_seconds=26)
    return step, cut


def test_a_partner_taken_first_keeps_its_place_but_the_lead_opens_and_closes(tmp_path):
    step, cut = _pairs(tmp_path)
    plan = step.plan(cut)
    [unit] = plan.units
    assert unit.effect == "split" and unit.chosen == ("early", "lead") and not unit.extra
    assert shown_rows(unit, WIDE) == [1, 0]
    assert unit.beats == 10 and unit.leaves == 8
    assert [row.enters for row in unit.pictures] == [2, 0]
    assert plan == step.plan(cut)
    assert not step.plan(replace(cut, allowed_seconds=cut.seconds)).units
    separate = replace(cut, shots=tuple(replace(s, slot=(), seconds=3) for s in cut.shots))
    assert not step.plan(separate).units
    assert not fit_units(separate, plan.units, plan.beat_seconds).effects
    moving = (replace(cut.shots[0], moving=True), *cut.shots[1:])
    assert not step.plan(replace(cut, shots=moving)).units
    lost = replace(cut, shots=cut.shots[1:])
    assert not fit_units(lost, plan.units, plan.beat_seconds, departed={"early"}).effects


def test_auto_pays_for_the_slide_only_when_it_plays(tmp_path):
    step, cut = _pairs(tmp_path, level="auto")
    # Drawing costs about 14 seconds on two cores or 2.3 on eighteen, plus two seconds of growth.
    slow = RenderBudget(5, 2, 1)
    fast = replace(slow, cpus=18)
    plain = replace(step, budget=lambda _: slow).plan(cut)
    assert not plain.units
    fitted = fit_units(cut, plain.units, plain.beat_seconds)
    assert [row.shots for row in fitted.sequence[:2]] == [("early",), ("lead",)]
    [unit] = replace(step, budget=lambda _: fast).plan(cut).units
    assert unit.effect == "split"
    assert not slow.fits(fit_units(cut, [unit], plain.beat_seconds))
    tight = replace(cut, allowed_seconds=cut.seconds, may_grow=0)
    assert RenderBudget(0, 2, 1).fits(fit_units(tight, [unit], plain.beat_seconds))


def test_a_worker_can_slide_a_pair_the_requester_cannot_draw(tmp_path, monkeypatch):
    # WHY: the requester's container has too little memory for a group at 1080p.
    monkeypatch.setattr(
        "immich_memories.analysis.dynamic.split_pair.memory_budget",
        lambda: MemoryBudget(2**30, "container limit"),
    )
    local, cut = _pairs(tmp_path, level="auto")
    assert not local.plan(cut).units
    limited, _ = _pairs(tmp_path, level="auto", worker=("wall",))
    assert not limited.plan(cut).units
    capable, _ = _pairs(tmp_path, level="auto", worker=("split",))
    assert [unit.effect for unit in capable.plan(cut).units] == ["split"]


def test_one_pair_gets_the_slide_and_the_film_keeps_both_pairs(tmp_path):
    step, cut = _pairs(tmp_path)
    slot = ("a", "b")
    other = tuple(CutShot(key, 4, slot=slot) for key in slot)
    shots = (*cut.shots, *other)
    cut = replace(cut, shots=shots, allowed_seconds=32)
    seen = set()
    for seed in (0, 1):
        plan = replace(step, seed=seed).plan(cut)
        [unit] = plan.units
        seen.add(unit.chosen)
        assert unit.effect == "split" and unit.chosen in (slot, ("early", "lead"))
        fitted = fit_units(cut, plan.units, plan.beat_seconds)
        assert [key for row in fitted.sequence for key in row.shots] == [s.asset_id for s in shots]
    assert seen == {slot, ("early", "lead")}


@pytest.mark.parametrize(
    ("orientation", "shape", "faces"),
    [
        ("square", 0.75, ()),
        ("landscape", 1.5, ()),
        ("portrait", 0.75, ()),
        ("landscape", 0.75, _AT_BOTH_ENDS),
    ],
)
def test_the_planner_does_not_offer_an_unsafe_split(tmp_path, orientation, shape, faces):
    step, cut = _pairs(tmp_path, orientation=orientation, shape=shape, faces=faces)
    assert not step.plan(cut).units


def _film(shape: str, extras: int, crowded: _KIND, *, theme: bool, small: _KIND = lambda _: False):
    """A photo a day, and so many extra pictures around the tenth of this shape. On the `crowded`
    ones somebody stands at each end, and the `small` ones have few pixels."""
    days = 20
    at = [_START + timedelta(days=n) for n in range(days)]
    shots = tuple(CutShot(f"shot-{n}", 5.0, taken_at=at[n]) for n in range(days))
    photos = tuple(
        FilmPhoto(f"shot-{n}", at[n], f"m{n}", n, 5.0, False, shape) for n in range(days)
    )
    pictures = tuple(
        ExtraPicture(
            f"extra-{n}",
            at[10] - timedelta(minutes=10 * (n + 1)),
            "m10",
            10,
            "shot-10",
            "moment",
            "",
            False,
            1 - n / 100,
            shape,
        )
        for n in range(extras)
    )
    aspect = 4 / 3 if shape == "landscape" else 3 / 4
    of = {row.asset_id: n for n, row in enumerate(pictures)}

    def seen(asset_id: str, box: tuple[int, int]) -> ScenePicture:
        n = of.get(asset_id)
        faces = _AT_BOTH_ENDS if n is not None and crowded(n) else ()
        pixels = 40.0 if n is not None and small(n) else float(box[0])
        return ScenePicture(aspect, faces, key=asset_id, pixels=pixels)

    material = GroupMaterial(
        photos,
        pictures,
        ties={row.asset_id: ("event",) for row in (*photos, *pictures)},
        themes=(Theme(("shot-10",), tuple(of)),) if theme else (),
        screen=GroupScreen(_CANVAS[shape], seen),
    )
    return SettledCut(shots, 12.0, seed=7, beat_seconds=0.5, material=material)


def _planned(cut: SettledCut, orientation: str, *, theme: bool) -> Sequence[Unit]:
    if theme:
        return themed_passages(cut, orientation)[1]
    return list(ManyPictures(orientation).units(cut))


@pytest.mark.parametrize("theme", [True, False])
@pytest.mark.parametrize("shape", ["landscape", "portrait"])
@pytest.mark.parametrize("extras", [9, 12, 18])
def test_every_picture_of_a_planned_group_has_a_place_in_it(shape, extras, theme):
    found = lost = 0
    for seed in range(12):
        there = _film(shape, extras, lambda n: n % 4 == 0, theme=theme)
        cut = replace(there, seed=seed)
        nobody_asks = replace(cut, material=replace(cut.material, screen=None))
        for unit in _planned(nobody_asks, shape, theme=theme):
            lost += bool(without_a_place(unit, cut))
        for unit in _planned(cut, shape, theme=theme):
            found += 1
            assert not without_a_place(unit, cut)

    assert found >= 10
    # The same films lose groups when nobody asks, or this says nothing.
    assert lost


def test_a_theme_with_one_picture_too_few_for_its_kind_gets_another_kind():
    """Eight pictures fill the smallest mosaic of a wide film. With one of them that fits nowhere,
    the seven others are still a group."""
    cut = _film("portrait", 8, lambda n: n == 3, theme=True)
    wide = replace(cut.material.screen, canvas=_CANVAS["landscape"])
    cut = replace(cut, material=replace(cut.material, screen=wide))

    _, (unit,) = themed_passages(cut, "landscape", (MOSAIC, "cloud"))

    shown = {unit.pictures[n].asset_id for n in shown_rows(unit, WIDE)}
    assert unit.effect == "cloud"
    assert len(shown) >= 7


def test_a_picture_too_small_for_its_place_is_left_out_too():
    cut = _film("portrait", 14, lambda _: False, theme=True, small=lambda n: n == 5)

    _, (unit,) = themed_passages(cut, "portrait", (MOSAIC,))

    assert "extra-5" not in unit.extra


def test_a_group_that_lost_too_many_is_made_anew_of_what_is_left():
    cut = _film("portrait", 8, lambda _: False, theme=True)
    _, (unit,) = themed_passages(cut, "landscape", (MOSAIC,))
    gone = set(unit.extra[:2])

    again = list(group_again(unit, gone, cut.material, WIDE, cut.seed))

    assert again
    for other in again:
        assert gone.isdisjoint(other.extra)
        assert set(other.extra) <= set(unit.extra)
        assert (other.at, other.anchor) == (unit.at, unit.anchor)
        assert shown_rows(other, WIDE) is not None


def test_nothing_is_made_of_too_few_pictures():
    cut = _film("portrait", 8, lambda _: False, theme=True)
    _, (unit,) = themed_passages(cut, "landscape", (MOSAIC,))

    assert not list(group_again(unit, set(unit.extra[:5]), cut.material, WIDE, cut.seed))


@pytest.mark.parametrize("crowded", [False, True])
def test_the_film_photo_with_a_face_gets_the_large_place_if_it_fits(crowded):
    cut = _film("landscape", 4, lambda _: False, theme=False)
    person = "shot-10"

    def seen(key, box):
        faces = _AT_BOTH_ENDS if crowded else (FaceBox(0.25, 0.3, 0.39, 0.5, named=False),)
        if key != person:
            faces = ()
        return ScenePicture(4 / 3, faces, key=key, pixels=box[0])

    photos = tuple(replace(p, empty=p.asset_id != person) for p in cut.material.photos)
    screen = GroupScreen(_CANVAS["landscape"], seen)
    cut = replace(cut, material=replace(cut.material, photos=photos, screen=screen))
    groups = [
        unit
        for seed in range(12)
        for unit in ManyPictures("landscape").units(replace(cut, seed=seed))
        if unit.effect in {INSET, LARGE}
    ]
    assert {unit.effect for unit in groups} == {INSET, LARGE}
    for unit in groups:
        expected = "shot-9" if crowded and unit.effect == INSET else person
        assert unit.chosen == (expected,), unit.effect
        assert set(unit.extra) == {row.asset_id for row in cut.material.extras}


def test_when_only_an_extra_photo_has_a_face_it_gets_a_turn_on_the_carousel():
    original = _film("landscape", 4, lambda _: False, theme=False)
    photos = tuple(replace(p, empty=True) for p in original.material.photos)
    cut = replace(original, material=replace(original.material, photos=photos))

    def seen(key, box):
        faces = (FaceBox(0.25, 0.3, 0.39, 0.5, named=False),) if key == "extra-0" else ()
        return ScenePicture(4 / 3, faces, key=key, pixels=box[0])

    screen = GroupScreen(_CANVAS["landscape"], seen)
    person = replace(cut, material=replace(cut.material, screen=screen))
    unknown = replace(cut, material=replace(cut.material, screen=None))
    changed = set()
    for seed in range(12):
        before = list(ManyPictures("landscape").units(replace(cut, seed=seed)))
        assert before == list(ManyPictures("landscape").units(replace(unknown, seed=seed)))
        if not before or before[0].effect not in {INSET, LARGE}:
            continue
        (after,) = ManyPictures("landscape").units(replace(person, seed=seed))
        assert after.effect == CAROUSEL
        assert after.chosen == before[0].chosen
        assert after.extra == before[0].extra
        assert after.needs[0].comfortable <= before[0].needs[0].comfortable
        changed.add(before[0].effect)
    assert changed == {INSET, LARGE}
