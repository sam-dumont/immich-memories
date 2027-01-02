"""Where groups of pictures go in a film, what they show, and that a film may go without."""

from __future__ import annotations

import statistics
from collections import Counter
from dataclasses import replace
from datetime import datetime, timedelta
from itertools import pairwise, product
from pathlib import Path

import pytest

from immich_memories.analysis.dynamic import many_pictures as planner
from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.cut import CutShot, SettledCut
from immich_memories.analysis.dynamic.fit import fit_units
from immich_memories.analysis.dynamic.group_picks import picked
from immich_memories.analysis.dynamic.group_places import SPARE
from immich_memories.analysis.dynamic.group_times import BOTH, CLOSES, OPENS, SHOWN
from immich_memories.analysis.dynamic.looks import ShotLook
from immich_memories.analysis.dynamic.many_pictures import ManyPictures
from immich_memories.analysis.dynamic.shared_joins import shared_joins
from immich_memories.analysis.dynamic.step import DynamicStep
from immich_memories.analysis.dynamic.units import GROUP, JOIN, Passage, Unit
from immich_memories.analysis.facts.subject_framing import FaceBox
from immich_memories.analysis.structure.group_material import (
    ExtraPicture,
    FilmPhoto,
    GroupMaterial,
    GroupScreen,
)
from immich_memories.processing.group_grids import (
    CAROUSEL,
    CLOUD,
    INSET,
    LARGE,
    MOSAIC,
    STACK,
    STILLS,
    WALL,
)
from immich_memories.processing.group_scene import ScenePicture

_FIRST_DAY = datetime(2024, 3, 1, 12)


def _film(
    shots: int = 60,
    extras_a_day: int = 20,
    *,
    starred: tuple[int, ...] = (),
    videos: tuple[int, ...] = (),
    cards: dict[int, str] | None = None,
    seed: int = 1,
) -> SettledCut:
    """A shot a day of four seconds, with extra pictures taken in the hours after each."""
    days = [_FIRST_DAY + timedelta(days=n) for n in range(shots)]
    cut = tuple(
        CutShot(
            f"shot-{n}",
            4.0,
            moving=n in videos,
            favourite=n in starred,
            taken_at=day,
            card=(cards or {}).get(n),
        )
        for n, day in enumerate(days)
    )
    photos = tuple(
        FilmPhoto(f"shot-{n}", day, "", n, 4.0, n in starred, "portrait", empty=n % 3 == 0)
        for n, day in enumerate(days)
        if n not in videos and 0 < n < shots - 1
    )
    extras = tuple(
        ExtraPicture(
            f"extra-{n}-{m}",
            day + timedelta(minutes=30 * (m + 1)),
            "",
            n + 1,
            f"shot-{n}",
            "period",
            "",
            False,
            0.5,
            "portrait",
        )
        for n, day in enumerate(days)
        for m in range(extras_a_day)
    )
    material = GroupMaterial(photos, extras, ties=_outings(photos, extras))
    return SettledCut(cut, 6.5, seed=seed, beat_seconds=0.6, material=material)


def _outings(
    photos: tuple[FilmPhoto, ...], extras: tuple[ExtraPicture, ...]
) -> dict[str, tuple[str, ...]]:
    """Every photo is of an outing of its own, and so are the pictures beside it."""
    beside = {photo.asset_id: photo.asset_id for photo in photos}
    beside |= {extra.asset_id: extra.beside for extra in extras}
    return {key: (f"outing {shot}",) for key, shot in beside.items()}


def _with_extras(cut: SettledCut, extras: tuple[ExtraPicture, ...]) -> SettledCut:
    photos = cut.material.photos
    return replace(cut, material=GroupMaterial(photos, extras, ties=_outings(photos, extras)))


def _planned(cut: SettledCut, orientation: str = "portrait") -> tuple[Unit, ...]:
    step = DynamicStep(cut.seed, (ManyPictures(orientation),), cut.material)
    return step.plan(cut).units


@pytest.mark.parametrize("orientation", ["landscape", "portrait"])
def test_only_pictures_of_the_photos_own_moment_can_flip_in_one_window(orientation):
    ordinary = _film(shots=32, extras_a_day=10)
    extras = tuple(
        replace(row, purpose="moment" if n % 10 < 7 else "period")
        for n, row in enumerate(ordinary.material.extras)
    )
    cut = _with_extras(ordinary, extras)
    by_id = {row.asset_id: row for row in extras}
    seen = []
    for seed in range(10):
        plain = _planned(replace(ordinary, seed=seed), orientation)
        assert all(unit.effect != "inset_burst" for unit in plain)
        groups = _planned(replace(cut, seed=seed), orientation)
        assert [unit.key for unit in groups] == [unit.key for unit in plain]
        for unit in groups:
            if unit.effect != "inset_burst":
                continue
            seen.append(unit)
            assert all(
                by_id[key].purpose == "moment" and by_id[key].beside == unit.key
                for key in unit.extra
            )
            beats = [row.enters for row in unit.pictures[1:] if not row.options.get(SPARE)]
            assert beats == list(range(2, 8))
    assert seen
    assert all(unit.effect != "inset_burst" for unit in _planned(cut, "square"))


def test_an_inset_burst_needs_three_photos_of_its_moment_and_room_to_show_them(monkeypatch):
    # WHY: where no burst fits, there should be no substitute hiding the plain shot.
    monkeypatch.setattr(planner, "_turns", lambda *_, **__: [[("inset_burst",)]] * 2)
    cut = _film(shots=16, extras_a_day=3)
    extras = tuple(replace(row, purpose="moment") for row in cut.material.extras)
    moment = replace(cut.material, extras=extras)
    assert _planned(replace(cut, material=moment))
    wrong = tuple(
        replace(row, beside="another") if n % 3 == 0 else row for n, row in enumerate(extras)
    )
    assert not _planned(replace(cut, material=replace(moment, extras=wrong)))

    face = FaceBox(0.01, 0.01, 0.99, 0.99, named=False)
    screen = GroupScreen(
        (1080, 1920),
        lambda key, _box: ScenePicture(9 / 16, (face,) if key.startswith("shot") else ()),
    )
    assert not _planned(replace(cut, material=replace(moment, screen=screen)))


def _start(cut: SettledCut, unit: Unit) -> float:
    names = [shot.asset_id for shot in cut.shots]
    return sum(shot.seconds for shot in cut.shots[: names.index(unit.chosen[0])])


def _starts(cut: SettledCut) -> list[float]:
    """When each group starts, in seconds of the finished film."""
    step = DynamicStep(cut.seed, (ManyPictures("portrait"),), cut.material)
    plan = step.plan(cut)
    film = fit_units(cut, plan.units, 0.6)
    starts, at = [], 0.0
    for row in film.sequence:
        if row.unit.kind == GROUP:
            starts.append(at)
        at += film.lengths.get(row.unit.pictures[0].asset_id, row.seconds)
    return starts


def test_a_film_gets_about_one_group_every_forty_seconds():
    apart = []
    for seed in range(12):
        starts = _starts(_film(seed=seed))
        assert 5 <= len(starts) <= 7
        assert starts[0] >= 6
        apart += [b - a for a, b in pairwise(starts)]
    assert 35 <= statistics.median(apart) <= 45
    assert sum(33 <= gap <= 48 for gap in apart) >= 0.9 * len(apart)


def _playing(cut: SettledCut, seconds: float) -> SettledCut:
    """The same film with every photo a Live Photo that plays this long, without speech."""
    shots = (replace(shot, seconds=seconds, moving=True, can_stand=True) for shot in cut.shots)
    return replace(cut, shots=tuple(shots))


@pytest.mark.parametrize("shots", [16, 30, 60])
def test_a_film_whose_photos_all_play_gets_the_groups_of_one_with_plain_photos(shots):
    for seed in range(12):
        plain = _film(shots, seed=seed)
        # An iPhone's Live Photo is three seconds long: a minute of them is more shots.
        short = _playing(_film(shots * 4 // 3, seed=seed), 3.0)

        assert _planned(_playing(plain, 4.0)) == _planned(plain)
        assert len(_planned(short)) >= len(_planned(plain)) - 1
        assert _planned(short)


def test_every_proposal_fits_a_film_with_time_for_it():
    """What the maker says a group needs passes the plan's own checks, smaller ones included."""
    cut = _film(200)
    for unit in ManyPictures("portrait").units(cut):
        assert fit_units(cut, (), 0.6, proposed=[unit]).left_out == 0


def test_a_film_without_extra_pictures_gets_no_group():
    assert _planned(_film(extras_a_day=0)) == ()


def test_a_film_with_few_pictures_gets_the_kinds_that_show_few():
    for seed in range(6):
        units = _planned(_film(extras_a_day=3, seed=seed))
        assert units
        assert {unit.effect for unit in units} <= {STILLS, INSET, LARGE}


@pytest.mark.parametrize("count", [4, 5, 6, 7])
def test_a_stack_needs_at_least_five_pictures_including_the_film_photo(monkeypatch, count):
    # WHY: let the stack have the first choice at every turn.
    monkeypatch.setattr(planner, "_turns", lambda *_, **__: [[(STACK,)], [(STACK,)]])
    groups = _planned(_film(extras_a_day=count - 1))
    assert {len(unit.pictures) for unit in groups} == ({count} if count >= 5 else set())


def _tied(cut: SettledCut, ties: dict[str, tuple[str, ...]]) -> SettledCut:
    return replace(cut, material=replace(cut.material, ties=ties))


def test_pictures_of_the_same_days_with_nothing_in_common_make_no_group():
    """Around every photo there are twenty pictures, each of something else."""
    cut = _film()
    everything = (*cut.material.photos, *cut.material.extras)
    assert _planned(cut)
    assert _planned(_tied(cut, {row.asset_id: (row.asset_id,) for row in everything})) == ()
    assert _planned(_tied(cut, {})) == ()


@pytest.mark.parametrize("subject", ["outing 1", "person kit", "place L01"])
def test_an_outing_a_person_or_a_place_holds_a_group_together(subject):
    """Half the pictures around each photo show what it shows; only those are in its group."""
    cut = _film(extras_a_day=40)
    ours = {row.asset_id for row in cut.material.extras[::2]}
    ties = {row.asset_id: (subject,) for row in cut.material.photos}
    ties |= dict.fromkeys(ours, (subject,))
    units = _planned(_tied(cut, ties))
    assert units
    assert all(set(unit.extra) <= ours for unit in units)


def test_the_pictures_of_a_group_all_share_the_same_thing():
    """The photo is of an outing and of a person: a group shows the one or the other, no mix."""
    cut = _film(extras_a_day=40)
    ties = {row.asset_id: ("outing 1", "person kit") for row in cut.material.photos}
    for n, row in enumerate(cut.material.extras):
        ties[row.asset_id] = ("outing 1",) if n % 2 else ("person kit",)
    units = _planned(_tied(cut, ties))
    assert units
    assert all(len({ties[key] for key in unit.extra}) == 1 for unit in units)


@pytest.mark.parametrize("day", [7, 13])
def test_a_film_with_pictures_for_one_group_gets_it_wherever_they_are(day):
    """A minute of film: when its group is due is drawn before anyone looks where it can stand."""
    for seed in range(30):
        cut = _film(16, seed=seed)
        there = tuple(extra for extra in cut.material.extras if extra.beside == f"shot-{day}")
        groups = _planned(_with_extras(cut, there))
        assert [unit.chosen for unit in groups] == [(f"shot-{day}",)]


def test_a_place_whose_pictures_are_too_much_alike_leaves_the_group_to_another():
    """One photo has the most pictures, all of the same few seconds; the next one has enough."""
    for seed in range(30):
        cut = _film(16, seed=seed)
        alike = tuple(
            replace(extra, taken=cut.material.photos[4].taken + timedelta(hours=1, seconds=n))
            for n, extra in enumerate(e for e in cut.material.extras if e.beside == "shot-5")
        )
        others = tuple(e for e in cut.material.extras if e.beside == "shot-6")[:12]
        groups = _planned(_with_extras(cut, (*alike, *others)))
        assert [unit.chosen for unit in groups] == [("shot-6",)]


def test_a_short_film_goes_without():
    assert _planned(_film(3)) == ()


def test_a_short_film_gets_a_smaller_group_where_a_full_one_would_last_too_long(monkeypatch):
    """Eight cards take eleven seconds, more than a film of forty has for them."""
    monkeypatch.setattr(planner, "_turns", lambda *_, **__: [[(CAROUSEL,)], [(CAROUSEL,)]])
    for seed in range(10):
        cut = _film(11, seed=seed, videos=tuple(n for n in range(11) if n % 3))
        units = _planned(cut)
        assert units
        for unit in units:
            shown = [row for row in unit.pictures if not row.options.get(SPARE)]
            assert 5 <= len(shown) < 8
            assert len(unit.pictures) == len(shown) + 4


def test_a_smaller_carousel_leaves_room_for_the_wall_on_another_day(monkeypatch):
    # The cut cannot give up a second. A full carousel and a wall need ten
    # seconds more than their two photos. A smaller carousel brings that down to 6.4.
    monkeypatch.setattr(planner, "_turns", lambda *_, **__: [[(CAROUSEL,)], [(WALL,)]])
    calm = replace(_film(26), shortest_photo=4.0)
    lively = replace(calm, shortest_photo=3.35)
    for cut in (calm, lively):
        groups = _planned(cut)
        assert [unit.effect for unit in groups] == [CAROUSEL, WALL]
        assert not fit_units(cut, groups, cut.beat_seconds).refused


# Per kind: how its photo shows, when it comes and goes, when the others come, and how long it
# lasts with its most pictures, in beats.
_AS_IN_THE_FILM = {
    WALL: (OPENS, 0, None, {2, 3, 4, 5}, 11),
    MOSAIC: (CLOSES, 1, 10, {1, 2, 3}, 13),
    CLOUD: (BOTH, 2, 12, {3, 4, 5}, 15),
    CAROUSEL: (CLOSES, 14, 16, {0, 2, 4, 6, 8, 10, 12}, 19),
    STACK: (CLOSES, 6, 7, {0, 1, 2, 3, 4, 5}, 10),
    LARGE: (OPENS, 2, None, {3, 5, 7, 9}, 13),
    STILLS: (OPENS, 0, None, {2, 4, 6, 8}, 11),
    INSET: (OPENS, 0, 14, {2, 5, 8, 11}, 14),
}


def test_every_kind_keeps_the_beats_of_the_film_it_comes_from():
    units = [unit for seed in range(6) for unit in _planned(_film(seed=seed))]
    assert {unit.effect for unit in units} == set(_AS_IN_THE_FILM)
    for unit in units:
        shows, enters, leaves, others, beats = _AS_IN_THE_FILM[unit.effect]
        (photo,) = (row for row in unit.pictures if row.role == "chosen")
        assert (photo.options[SHOWN], photo.enters, unit.leaves) == (shows, enters, leaves)
        assert {row.enters for row in unit.pictures if row is not photo} == others
        assert unit.needs[0].comfortable == beats


def test_never_two_of_a_kind_in_a_row_and_every_kind_before_one_comes_back():
    alike = [{WALL, MOSAIC}, {LARGE, INSET}]
    for seed in range(20):
        kinds = [unit.effect for unit in _planned(_film(110, seed=seed))]
        for a, b in pairwise(kinds):
            assert a != b
            assert {a, b} not in alike
        assert len(set(kinds[:8])) >= 6


def test_kinds_that_look_alike_stay_apart_where_a_group_is_missing_between_them():
    alike = [{WALL, MOSAIC}, {LARGE, INSET}]
    for seed in range(20):
        cut = _film(110, seed=seed)
        # Two weeks in every five have no picture to add.
        kept = tuple(extra for extra in cut.material.extras if extra.after % 35 < 21)
        cut = replace(cut, material=replace(cut.material, extras=kept))
        kinds = [unit.effect for unit in _planned(cut)]
        assert len(kinds) >= 5
        assert not any(a == b or {a, b} in alike for a, b in pairwise(kinds))


@pytest.mark.parametrize("kind", [WALL, CLOUD, CAROUSEL])
def test_a_group_is_never_of_the_kind_a_passage_next_to_it_shows(kind):
    alike = {WALL, MOSAIC} if kind == WALL else {kind}
    beside = set()
    for seed in range(20):
        cut = replace(_film(110, seed=seed), passages=(Passage(("shot-55",), kind=kind),))
        kinds = {
            int(unit.chosen[0].split("-")[1]): unit.effect
            for unit in ManyPictures("portrait").units(cut)
        }
        beside |= {kinds[max(n for n in kinds if n < 55)], kinds[min(n for n in kinds if n > 55)]}

    assert beside
    assert not beside & alike


def test_none_leans_like_the_group_before_it_or_comes_like_the_last_of_its_kind():
    straight = {WALL, STILLS}
    for seed in range(12):
        units = _planned(_film(200, seed=seed))
        for a, b in pairwise(unit.options.get("lean", 0) for unit in units):
            assert a * b <= 0
        for kind in {unit.effect for unit in units}:
            looks = [unit.options for unit in units if unit.effect == kind]
            assert all(a["way"] == -b["way"] for a, b in pairwise(looks))
            assert len({look["seed"] for look in looks}) == len(looks)
            assert all(("lean" in look) == (kind not in straight) for look in looks)


def test_every_group_is_as_full_as_it_can_be_and_has_spare_pictures():
    counts = {CLOUD: 9, CAROUSEL: 8, STACK: 7, STILLS: 5, INSET: 5, LARGE: 5}
    for seed in range(6):
        for unit in _planned(_film(extras_a_day=24, seed=seed)):
            spare = [row for row in unit.pictures if row.options.get(SPARE)]
            shown = len(unit.pictures) - len(spare)
            grids = {WALL: (12, 16, 20), MOSAIC: (9, 12)}
            assert shown in grids.get(unit.effect, (counts.get(unit.effect),))
            assert len(spare) == 4
            assert unit.pictures[-4:] == tuple(spare)
            dates = [row.taken_at for row in unit.pictures if row.role != "chosen"]
            assert dates[: shown - 1] == sorted(dates[: shown - 1])


def test_the_pictures_of_an_inset_run_never_lie_over_somebody():
    empty = {photo.asset_id for photo in _film().material.photos if photo.empty}
    units = [unit for seed in range(12) for unit in _planned(_film(seed=seed))]
    under = {unit.chosen[0] for unit in units if unit.effect == INSET}
    assert under
    assert under <= empty
    assert {unit.chosen[0] for unit in units} - empty


def test_quick_stills_show_only_pictures_of_the_shape_of_the_film():
    """A wide photo on an upright screen lost more than half of itself."""
    cut = _film(extras_a_day=24)
    extras = tuple(
        replace(extra, shape="landscape") if n % 3 else extra
        for n, extra in enumerate(cut.material.extras)
    )
    wide = {extra.asset_id for extra in extras if extra.shape == "landscape"}
    units = [
        unit
        for seed in range(12)
        for unit in _planned(replace(_with_extras(cut, extras), seed=seed))
    ]
    assert not {key for unit in units if unit.effect == STILLS for key in unit.extra} & wide
    assert {key for unit in units for key in unit.extra} & wide
    only_wide = tuple(extra for extra in extras if extra.shape == "landscape")
    kinds = {
        unit.effect
        for seed in range(12)
        for unit in _planned(replace(_with_extras(cut, only_wide), seed=seed))
    }
    assert STILLS not in kinds
    assert len(kinds) >= 4


def test_a_picture_that_changes_leaves_the_other_groups_as_they_were():
    for seed in range(6):
        cut = _film(seed=seed)
        before = _planned(cut)
        changed = before[len(before) // 2]
        gone = changed.extra[0]
        left = tuple(extra for extra in cut.material.extras if extra.asset_id != gone)
        after = _planned(replace(cut, material=replace(cut.material, extras=left)))

        def rest(units: tuple[Unit, ...], own: Unit = changed) -> list[Unit]:
            return [unit for unit in units if unit.chosen != own.chosen]

        assert rest(after) == rest(before)
        assert gone not in {key for unit in after for key in unit.extra}


def test_only_an_upright_photo_opens_a_group_that_shows_it_large():
    cut = _film(110)
    photos = tuple(
        replace(photo, shape="landscape" if photo.position % 2 else "portrait")
        for photo in cut.material.photos
    )
    cut = replace(cut, material=replace(cut.material, photos=photos))
    large = [unit for unit in _planned(cut) if unit.effect in {WALL, CAROUSEL, STILLS}]
    assert {unit.effect for unit in large} == {WALL, CAROUSEL, STILLS}
    assert all(int(unit.chosen[0].split("-")[1]) % 2 == 0 for unit in large)


def test_wide_pictures_come_last_where_they_would_lose_most_of_themselves():
    cut = _film(110)
    extras = tuple(
        replace(extra, shape="landscape" if n % 2 else "portrait")
        for n, extra in enumerate(cut.material.extras)
    )
    cut = replace(cut, material=replace(cut.material, extras=extras))
    wide = {extra.asset_id for extra in extras if extra.shape == "landscape"}
    units = [unit for unit in _planned(cut) if unit.effect in {CAROUSEL, STILLS}]
    assert units
    assert sum(row in wide for unit in units for row in unit.extra) < 0.25 * sum(
        len(unit.extra) for unit in units
    )


def test_a_film_whose_shape_nobody_knows_gets_no_groups():
    assert _planned(_film(), "") == ()


def test_the_whole_group_stands_at_least_two_and_a_half_seconds():
    for unit in _planned(_film()):
        if unit.effect not in {WALL, MOSAIC}:
            continue
        arrived = max(row.enters for row in unit.pictures)
        until = unit.leaves if unit.leaves is not None else unit.needs[0].comfortable
        # Even at the shortest it may be made.
        assert (until - arrived) * 0.6 * unit.needs[0].least / unit.needs[0].comfortable >= 2.5


def test_starred_photos_keep_their_own_shot_when_another_can_take_the_group():
    # However near a starred one stands to the time a group is due, at the film's end too.
    for (shots, others), seed in product(((56, 2), (60, 4)), range(20)):
        starred = tuple(n for n in range(shots) if n % others != 1)
        units = _planned(_film(shots, starred=starred, seed=seed))
        assert units
        assert not any(row.starred for unit in units for row in unit.pictures)


def test_a_starred_photo_is_left_alone_even_by_a_kind_that_only_suits_that_one():
    """Every starred photo here has nobody on it, the others have: an inset run fits only the
    starred ones, and another kind of group takes an unstarred one instead."""
    kinds = set[str]()
    for seed in range(20):
        cut = _film(starred=tuple(range(0, 60, 2)), seed=seed)
        photos = tuple(replace(photo, empty=photo.starred) for photo in cut.material.photos)
        units = _planned(replace(cut, material=replace(cut.material, photos=photos)))
        assert units
        assert not any(row.starred for unit in units for row in unit.pictures)
        kinds |= {unit.effect for unit in units}
    assert INSET not in kinds
    # With only starred photos around it, the inset run is there again.
    alone = _film(starred=tuple(range(60)))
    assert INSET in {
        unit.effect for seed in range(12) for unit in _planned(replace(alone, seed=seed))
    }


def test_a_film_of_stars_marks_the_one_it_takes():
    units = _planned(_film(starred=tuple(range(60))))
    assert units
    assert all(row.starred for unit in units for row in unit.pictures if row.role == "chosen")


def test_videos_are_never_taken():
    cut = _film(videos=tuple(range(0, 60, 3)))
    videos = {f"shot-{n}" for n in range(0, 60, 3)}
    assert not videos & {key for unit in _planned(cut) for key in unit.chosen}


def test_no_group_spans_a_card():
    cards = {n: f"month_divider_{n}" for n in range(1, 60)}
    assert all(len(unit.chosen) == 1 for unit in _planned(_film(cards=cards)))


def test_pictures_of_nearly_the_same_second_never_stand_together():
    cut = _film()
    twins = tuple(
        replace(e, asset_id=f"{e.asset_id}-b", taken=e.taken + timedelta(seconds=5))
        for e in cut.material.extras
    )
    cut = _with_extras(cut, (*cut.material.extras, *twins))
    units = _planned(cut)
    assert units
    for unit in units:
        times = sorted(datetime.fromisoformat(r.taken_at) for r in unit.pictures if r.taken_at)
        assert all((b - a).total_seconds() >= 20 for a, b in pairwise(times))


def test_no_picture_is_shown_twice_in_a_film():
    shown = [row.asset_id for unit in _planned(_film(200)) for row in unit.pictures]
    assert len(shown) == len(set(shown))


def test_the_same_film_has_the_same_groups_and_another_seed_others():
    assert _planned(_film(seed=3)) == _planned(_film(seed=3))
    looks = {
        tuple((unit.effect, unit.chosen, len(unit.pictures)) for unit in _planned(_film(seed=s)))
        for s in range(6)
    }
    assert len(looks) == 6


_SUBJECTS = ("boat", "garden", "stage", "cake")


def _of_subjects(subject_of: dict[str, str], photo: str) -> GroupMaterial:
    """What a film knows whose pictures show these subjects; "" is one nobody could compare."""

    def likeness(one: str, other: str) -> float | None:
        seen = [photo if key == "shot-5" else subject_of[key] for key in (one, other)]
        return None if "" in seen else 0.5 if seen[0] == seen[1] else 0.1

    cut = _film(40, 0)
    photos = cut.material.photos
    extras = tuple(
        ExtraPicture(
            key, _FIRST_DAY + timedelta(days=5, hours=1 + n), "", 6, "shot-5", "period", "",
            False, 0.5, "portrait",
        )
        for n, key in enumerate(subject_of)
    )  # fmt: skip
    ties = _outings(photos, extras)
    return GroupMaterial(photos, extras, ties=ties, likeness=likeness)


def test_the_darkest_picture_is_left_where_another_does():
    material = _of_subjects({f"extra-{n}": "boat" for n in range(5)}, "boat")
    extras = [replace(extra, dark=0.6 * (n == 2)) for n, extra in enumerate(material.extras)]
    photo = next(row for row in material.photos if row.asset_id == "shot-5")

    shown = [extra.asset_id for extra in picked(extras, [photo], 5, material)]

    assert "extra-2" not in shown[:3]
    assert len(shown) == 5


def test_the_nearest_days_come_first():
    cut = _film(40, 0)
    near = [_FIRST_DAY + timedelta(days=5, hours=1 + n) for n in range(8)]
    far = [_FIRST_DAY + timedelta(days=6, hours=-1 - n) for n in range(8)]
    extras = tuple(
        ExtraPicture(f"extra-{n}", at, "", 6, "shot-5", "period", "", False, 0.5, "portrait")
        for n, at in enumerate(at for pair in zip(far, near, strict=True) for at in pair)
    )
    photo = next(row for row in cut.material.photos if row.asset_id == "shot-5")
    shown = picked(extras, [photo], 6, cut.material)
    assert {extra.taken for extra in shown} == set(near[:6])


def test_a_join_never_stands_beside_a_groups_photo():
    """Groups are planned first. A join is drawn from the pictures of both its shots, and a photo
    in a group has no plain start or end to draw from."""
    look = ShotLook(3 / 4, (), lively=True)
    context = FilmContext(Path(), "year_in_review", (), orientation="portrait")
    for seed in range(20):
        cut = replace(_film(seed=seed), look=lambda _key: look)
        makers = (ManyPictures("portrait"), shared_joins(context))
        units = DynamicStep(seed, makers, cut.material).plan(cut).units
        grouped = {key for unit in units if unit.kind == GROUP for key in unit.chosen}
        joined = {key for unit in units if unit.kind == JOIN for key in unit.chosen}
        assert grouped and joined
        assert not grouped & joined


def _of_kinds(cut: SettledCut, extras: tuple[ExtraPicture, ...], **shots: int) -> SettledCut:
    """The film with these extra pictures, and so many shots of each kind."""
    made = _with_extras(cut, extras)
    return replace(made, material=replace(made.material, kinds=shots))


def _kinds_shown(cut: SettledCut) -> Counter[str]:
    """What the groups of six such films show beside the film's own photos."""
    kind = {extra.asset_id: extra.kind for extra in cut.material.extras}
    return Counter(
        kind[row.asset_id]
        for seed in range(6)
        for unit in _planned(replace(cut, seed=seed))
        for row in unit.pictures
        if row.role == "extra" and not row.options.get(SPARE)
    )


@pytest.mark.parametrize(("mostly", "hardly"), [("family", "things"), ("things", "family")])
def test_groups_show_what_the_film_shows(mostly, hardly):
    """A family's film has people beside its shots, and one of dogs or yarn has more of those."""
    cut = _film(extras_a_day=24)
    extras = tuple(
        replace(extra, kind=(mostly, hardly)[n % 2]) for n, extra in enumerate(cut.material.extras)
    )

    alike = _kinds_shown(_of_kinds(cut, extras))
    shown = _kinds_shown(_of_kinds(cut, extras, **{mostly: 57, hardly: 3}))

    assert alike[hardly] / alike.total() > 0.4
    assert shown[hardly] / shown.total() < 0.15
    # Nothing goes for want of it: the groups are as many, and as full.
    assert shown.total() == alike.total()


def test_a_film_of_two_kinds_has_both_in_its_groups():
    cut = _film(extras_a_day=24)
    extras = tuple(
        replace(extra, kind=("family", "horses")[n % 2])
        for n, extra in enumerate(cut.material.extras)
    )

    shown = _kinds_shown(_of_kinds(cut, extras, family=40, horses=20))

    assert 0.6 < shown["family"] / shown.total() < 0.75


def test_a_film_of_one_kind_or_of_none_known_picks_as_if_nobody_looked():
    cut = _film(extras_a_day=24)
    only = tuple(replace(extra, kind="things") for extra in cut.material.extras)

    assert _planned(_of_kinds(cut, only, things=60)) == _planned(cut)
    assert _planned(_of_kinds(cut, only)) == _planned(cut)
