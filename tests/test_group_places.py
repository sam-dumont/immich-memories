"""The plan never promises a group with a picture that has no place in it: it shows another one, or
another kind of group."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import datetime, timedelta

import pytest

from immich_memories.analysis.dynamic.cut import CutShot, SettledCut
from immich_memories.analysis.dynamic.group_places import shown_rows, without_a_place
from immich_memories.analysis.dynamic.many_pictures import ManyPictures
from immich_memories.analysis.dynamic.passages import group_again, themed_passages
from immich_memories.analysis.dynamic.units import Unit
from immich_memories.analysis.facts.subject_framing import FaceBox
from immich_memories.analysis.structure.group_material import (
    ExtraPicture,
    FilmPhoto,
    GroupMaterial,
    GroupScreen,
    Theme,
)
from immich_memories.processing.group_grids import CAROUSEL, INSET, LARGE, MOSAIC, WIDE
from immich_memories.processing.group_scene import ScenePicture

_START = datetime(2030, 5, 1, 12)
_CANVAS = {"landscape": (1920, 1080), "portrait": (1080, 1920), "square": (1080, 1080)}
# Somebody at each end of the picture: no narrower part of it shows both.
_AT_BOTH_ENDS = tuple(
    FaceBox(x, y, x + 0.08, y + 0.1, named=False) for x, y in ((0.01, 0.02), (0.9, 0.87))
)
_KIND = Callable[[int], bool]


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
