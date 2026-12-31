"""Passages: the film's shots of one subject together, and the dates going on after them."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from itertools import accumulate, pairwise
from pathlib import Path

import pytest

from immich_memories.analysis.dynamic.cost import Level
from immich_memories.analysis.dynamic.cut import CutShot, SettledCut, join_overlaps
from immich_memories.analysis.dynamic.passages import arranged, in_place, themed_passages
from immich_memories.analysis.dynamic.step import DynamicStep
from immich_memories.analysis.dynamic.units import (
    BEFORE,
    GROUP,
    PASSAGE,
    DynamicPlan,
    Need,
    Passage,
    Picture,
    Unit,
)
from immich_memories.analysis.structure.group_material import (
    ExtraPicture,
    FacesInTime,
    FilmPhoto,
    GroupMaterial,
    Theme,
)
from immich_memories.generate_dynamic import _with_passages
from immich_memories.processing.assembly_config import AssemblyClip
from immich_memories.processing.join_policy import ShotFacts, clip_facts
from immich_memories.route_map.names import ROUTE_TILTED

_START = datetime(2030, 5, 1, 12)
_DAYS = 24
# The film shows the sea on these days, and one theme says so.
_SEA = (12, 13, 14)


def _film(*, cards: dict[int, str] | None = None, seed: int = 7, sea=_SEA) -> SettledCut:
    """One photo a day, five seconds each, and three more pictures of every day at the sea."""
    cards = cards or {}
    at = [_START + timedelta(days=n) for n in range(_DAYS)]
    shots = tuple(
        CutShot(f"shot-{n}", 5.0, taken_at=at[n], card=cards.get(n)) for n in range(_DAYS)
    )
    photos = tuple(
        FilmPhoto(f"shot-{n}", at[n], f"m{n}", n, 5.0, False, "portrait") for n in range(_DAYS)
    )
    extras = tuple(
        ExtraPicture(
            f"sea-{n}-{m}",
            at[n] - timedelta(minutes=10 * (m + 1)),
            f"m{n}",
            n,
            f"shot-{n}",
            "moment",
            "",
            False,
            0.5,
            "portrait",
        )
        for n in sea
        for m in range(3)
    )
    theme = Theme(tuple(f"shot-{n}" for n in sea), tuple(extra.asset_id for extra in extras))
    ties = dict.fromkeys((*theme.shots, *theme.extras), ("the sea",))
    material = GroupMaterial(photos, extras, themes=(theme,), ties=ties)
    return SettledCut(shots, 12.0, seed=seed, beat_seconds=0.5, material=material)


def _order(cut: SettledCut) -> list[str]:
    return [shot.asset_id for shot in cut.shots]


def test_the_shots_of_a_passage_stand_where_its_last_one_was():
    assert in_place(list("abcdef"), Passage(("b", "e"))) == list("acdbef")


def test_a_shot_the_film_lost_leaves_the_others_together():
    assert in_place(list("acdef"), Passage(("b", "c", "e"))) == list("adcef")
    assert in_place(list("acdf"), Passage(("b", "e"))) is None


def test_a_theme_becomes_a_passage_with_its_pictures_before_its_last_shot():
    cut = _film()
    (passage,), (unit,) = themed_passages(cut, "portrait")
    there = arranged(cut, (passage,))

    assert passage.shots == ("shot-12", "shot-13", "shot-14")
    assert _order(there) == _order(cut)
    assert there.passages == (passage,)
    # The film's own shots keep the screen to themselves where there is time.
    assert not unit.chosen
    assert (unit.at, unit.anchor) == ("before", "shot-14")
    assert set(unit.extra) <= {extra.asset_id for extra in cut.material.extras}


@pytest.mark.parametrize(
    ("most", "in_4k", "passages"),
    [(Level.MEDIUM, False, 1), (Level.MEDIUM, True, 0), (Level.HEAVY, True, 1)],
)
def test_a_theme_without_a_group_the_machine_draws_stays_by_date(most, in_4k, passages):
    cut = _film()
    step = DynamicStep(
        7, material=cut.material, ceiling=lambda: most, orientation="portrait", in_4k=in_4k
    )

    plan = step.plan(cut)

    assert (len(plan.passages), len(plan.units)) == (passages, passages)


def test_the_dates_go_on_after_a_passage():
    (passage,), _units = themed_passages(_film(), "portrait")
    dates = [shot.taken_at for shot in arranged(_film(), (passage,)).shots]

    assert dates == sorted(dates)


@pytest.mark.parametrize("card", ["month_divider_2030-05", "location_card_1"])
def test_nothing_older_shows_after_a_card(card):
    """A map that arrives somewhere, or "June", is followed by what it announces. The passage ends
    at an earlier shot instead."""
    (passage,), _units = themed_passages(_film(cards={14: card}), "portrait")

    assert passage.shots == ("shot-12", "shot-13")


def test_without_an_earlier_shot_there_is_no_passage():
    assert themed_passages(_film(cards=dict.fromkeys(_SEA, "location_card")), "portrait") == (
        (),
        (),
    )


def test_shots_with_others_between_them_stay_where_they_are():
    """The film keeps the order it was chosen in, whatever its shots have in common, and shows
    nothing of the days it has left behind."""
    cut = _film(sea=(6, 10, 14))
    passages, units = themed_passages(cut, "portrait")

    assert _order(arranged(cut, passages)) == _order(cut)
    assert not [key for unit in units for key in unit.extra if key.startswith("sea-6-")]


def test_a_passage_shows_only_the_stories_its_shots_tell():
    cut = _film()
    told = {k: v for k, v in cut.material.ties.items() if not k.startswith("sea-12-")}
    other = {f"sea-12-{m}": ("another week",) for m in range(3)}
    material = replace(cut.material, ties=told | other)

    _passages, (unit,) = themed_passages(replace(cut, material=material), "portrait")

    assert unit.extra
    assert not [key for key in unit.extra if key.startswith("sea-12-")]


def test_a_shot_that_moves_still_knows_when_it_was_taken():
    film = _film()
    moved = {shot.asset_id: shot for shot in arranged(film, [Passage(("shot-6", "shot-14"))]).shots}

    assert moved["shot-6"].taken_at == moved["shot-14"].taken_at
    assert {key: shot.own_date for key, shot in moved.items()} == {
        shot.asset_id: shot.taken_at for shot in film.shots
    }


def test_a_shot_that_shares_its_screen_never_moves():
    cut = _film()
    shots = tuple(
        replace(shot, slot=("shot-10", "shot-11"))
        if shot.asset_id in {"shot-10", "shot-11"}
        else shot
        for shot in cut.shots
    )
    with pytest.raises(ValueError, match="shared screen"):
        arranged(replace(cut, shots=shots), (Passage(("shot-10", "shot-14")),))


@pytest.mark.parametrize("seed", range(5))
def test_the_same_request_makes_the_same_film(seed):
    assert themed_passages(_film(seed=seed), "portrait") == themed_passages(
        _film(seed=seed), "portrait"
    )


class _Map:
    """Plans one map, before this shot of the film."""

    extra_pictures = None

    def __init__(self, before: int, beats: float = 26.0) -> None:
        self.beside = (f"shot-{before - 1}", f"shot-{before}")
        self.beats = beats

    def units(self, _cut):
        need = Need(0, self.beats, self.beats)
        yield Unit(PASSAGE, (), ROUTE_TILTED, needs=(need,), beside=self.beside)


def _with_a_map(cut: SettledCut, before: int, beats: float = 26.0) -> DynamicPlan:
    step = DynamicStep(
        cut.seed, (), first=(_Map(before, beats),), material=cut.material, orientation="portrait"
    )
    return step.plan(cut)


def _kinds(plan: DynamicPlan) -> list[str]:
    return sorted(unit.kind for unit in plan.units)


@pytest.mark.parametrize(("before", "left"), [(14, (10, 11, 12)), (15, (10, 11, 12, 13))])
def test_a_map_keeps_its_two_shots_and_the_theme_has_the_others(before, left):
    plan = _with_a_map(_film(sea=(10, 11, 12, 13, 14)), before)

    assert _kinds(plan) == [GROUP, PASSAGE]
    (passage,) = plan.passages
    assert passage.shots == tuple(f"shot-{n}" for n in left)


def test_a_theme_elsewhere_stays_whole_beside_a_map():
    plan = _with_a_map(_film(), 20)

    assert _kinds(plan) == [GROUP, PASSAGE]
    assert plan.passages[0].shots == ("shot-12", "shot-13", "shot-14")


def test_a_theme_gets_the_time_a_map_leaves():
    """The map goes first: the longer it is, the less there is for the subject, up to none."""
    cut = _film()
    cut = replace(cut, shots=tuple(replace(shot, moving=True) for shot in cut.shots))
    cut = replace(cut, material=replace(cut.material, photos=()))

    alone = DynamicStep(cut.seed, (), cut.material, orientation="portrait").plan(cut)
    both, only_the_map = _with_a_map(cut, 20, 14.0), _with_a_map(cut, 20, 31.0)

    assert _kinds(alone) == [GROUP]
    assert _kinds(both) == [GROUP, PASSAGE]
    assert _kinds(only_the_map) == [PASSAGE]
    assert not only_the_map.passages


def test_shots_that_follow_a_card_together_show_nothing_older_than_the_first_of_them():
    cut = _film(cards={6: "month_divider_2030-05"}, sea=(6, 7, 8))
    (passage,), (unit,) = themed_passages(cut, "portrait")
    there = arranged(cut, (passage,))

    assert _order(there) == _order(cut)
    assert [shot.asset_id for shot in there.shots if shot.card] == ["shot-6"]
    shown = {extra.asset_id: extra.taken for extra in cut.material.extras}
    assert all(shown[key] >= _START + timedelta(days=6) for key in unit.extra)


def test_a_theme_without_room_at_its_best_place_stands_whole_at_its_other_one():
    cut = _film(sea=(*_SEA, 17, 18))
    (both,) = cut.material.themes
    sea = replace(both, shots=("shot-12", "shot-13", "shot-14"))
    other = replace(both, shots=("shot-17", "shot-18"))
    material = replace(cut.material, themes=(replace(sea, or_else=other),))
    cards = tuple(
        replace(s, card="month_divider_2030-05") if s.asset_id == "shot-14" else s
        for s in cut.shots
    )
    (passage,), _units = themed_passages(replace(cut, shots=cards, material=material), "portrait")

    assert passage.shots == ("shot-17", "shot-18")


def test_the_stronger_of_two_themes_is_in_more_films_but_not_in_all():
    """Both want the same days of the film, so it has room for one."""
    cut = _film()
    (sea,) = cut.material.themes
    weak = replace(sea, shots=("shot-13", "shot-14"), strength=0.4)
    cut = replace(cut, material=replace(cut.material, themes=(sea, weak)))

    first = [themed_passages(replace(cut, seed=seed), "portrait")[0][0].shots for seed in range(60)]

    assert first.count(sea.shots) > first.count(weak.shots) > 0


def test_a_film_never_goes_back_to_before_the_map_that_brought_it_here():
    """The map arrives before shot 13: the sea of the 12th is another place, by its shot or by its
    other pictures. "June" is no journey."""
    days = (12, 13, 14, 15)
    (sea,) = _film(sea=days).material.themes
    arrived, june = (
        _film(cards={13: card}, sea=days) for card in ("location_card_1", "month_divider_2030-05")
    )

    (passage,), (group,) = themed_passages(arrived, "portrait")
    (after_june,), _units = themed_passages(june, "portrait")

    assert "shot-12" not in passage.shots
    assert not [key for key in group.extra if key.startswith("sea-12-")]
    assert set(after_june.shots) < set(sea.shots)


def _kept_for_the_theme(cut: SettledCut, *names: str) -> GroupMaterial:
    """The same offer, with these pictures only for the theme to show."""
    kept = tuple(extra for extra in cut.material.extras if extra.asset_id in names)
    others = tuple(extra for extra in cut.material.extras if extra.asset_id not in names)
    return replace(cut.material, extras=others, of_themes=kept)


def test_a_passage_shows_the_pictures_only_its_theme_may_show():
    cut = _film()
    every = [extra.asset_id for extra in cut.material.extras]
    material = _kept_for_the_theme(cut, *every)

    _passages, (unit,) = themed_passages(replace(cut, material=material), "portrait")

    assert unit.extra
    assert set(unit.extra) <= set(every)


def test_no_other_effect_shows_them_or_what_looks_like_one_shown():
    """One maker asks for everything there is, on offer or not."""
    cut = _film()
    material = replace(
        _kept_for_the_theme(cut, "sea-12-0"),
        alike={"sea-12-0": tuple(f"sea-12-{m}" for m in (1, 2))},
        themes=(replace(cut.material.themes[0], extras=("sea-12-0", *_all_of(13), *_all_of(14))),),
    )
    offered: list[set[str]] = []

    class _Greedy:
        extra_pictures = ()

        def units(self, there: SettledCut):
            offered.append({extra.asset_id for extra in there.material.extras})
            yield Unit(GROUP, (Picture("shot-2"), Picture("sea-12-0", "extra")), effect="wall")

    step = DynamicStep(cut.seed, (_Greedy(),), material, orientation="portrait")
    plan = step.plan(cut)
    without = replace(step, material=replace(material, themes=())).plan(cut)

    assert "sea-12-0" in {key for unit in plan.units for key in unit.extra}
    assert not without.units
    themed, plain = offered
    assert not themed & {"sea-12-1", "sea-12-2"}
    assert {"sea-12-1", "sea-12-2"} <= plain


def _all_of(day: int) -> tuple[str, ...]:
    return tuple(f"sea-{day}-{m}" for m in range(3))


def test_a_second_theme_shows_nothing_that_looks_like_the_first():
    cut = _film(sea=(4, 5, 6, 16, 17, 18))
    first, second = (
        Theme(tuple(f"shot-{n}" for n in days), tuple(key for n in days for key in _all_of(n)))
        for days in ((4, 5, 6), (16, 17, 18))
    )
    cut = replace(cut, material=replace(cut.material, themes=(first, second)))
    alike = {early: _all_of(16) for early in first.extras}

    _passages, plain = themed_passages(cut, "portrait")
    _passages, careful = themed_passages(
        replace(cut, material=replace(cut.material, alike=alike)), "portrait"
    )

    def shown(units):
        return {key for unit in units for key in unit.extra}

    assert shown(plain) & set(first.extras) and shown(plain) & set(_all_of(16))
    assert not (shown(careful) & set(first.extras) and shown(careful) & set(_all_of(16)))


def test_a_theme_that_can_only_have_one_kind_of_group_chooses_first():
    """Six pictures make a carousel and nothing else; nine make any kind but a wall."""
    cut = _film(sea=(4, 5, 6, 16, 17, 18))
    many = Theme(
        ("shot-4", "shot-5", "shot-6"), tuple(key for n in (4, 5, 6) for key in _all_of(n))
    )
    few = Theme(
        ("shot-16", "shot-17", "shot-18"),
        tuple(key for n in (16, 17, 18) for key in _all_of(n)[:2]),
    )
    cut = replace(cut, material=replace(cut.material, themes=(many, few)))

    films = [themed_passages(replace(cut, seed=seed), "portrait")[1] for seed in range(20)]
    # The few come last in the film, so their group does too.
    kinds = [tuple(unit.effect for unit in _by_date(units)) for units in films if len(units) == 2]

    assert kinds
    assert all(last == "carousel" != first for first, last in kinds)
    # The seed still chooses among the others.
    assert len({first for first, _last in kinds}) > 1


def test_the_group_of_a_theme_differs_from_the_one_before_it_and_the_one_after_it():
    """Four themes with pictures for three kinds of group: one comes back, but not beside itself."""
    outings = [(2, 3, 4), (8, 9, 10), (14, 15, 16), (20, 21, 22)]
    cut = _film(sea=tuple(n for days in outings for n in days))
    themes = tuple(
        Theme(tuple(f"shot-{n}" for n in days), tuple(key for n in days for key in _all_of(n)))
        for days in outings
    )
    longer = tuple(replace(shot, seconds=10.0) for shot in cut.shots)
    cut = replace(cut, shots=longer, material=replace(cut.material, themes=themes))

    films = [_by_date(themed_passages(replace(cut, seed=n), "portrait")[1]) for n in range(40)]

    assert max(map(len, films)) == 4
    assert not any(a.effect == b.effect for units in films for a, b in pairwise(units))


@pytest.mark.parametrize("many_is_strong", [True, False])
def test_choosing_first_gives_a_theme_no_better_chance_of_a_place(many_is_strong):
    """Both want the same days, so the film has room for one: the stronger one, more often."""
    cut = _film()
    (sea,) = cut.material.themes
    few = replace(sea, shots=("shot-13", "shot-14"), extras=sea.extras[-6:])
    weak = replace(few if many_is_strong else sea, strength=0.4)
    strong = sea if many_is_strong else few
    cut = replace(cut, material=replace(cut.material, themes=(strong, weak)))

    first = [themed_passages(replace(cut, seed=seed), "portrait")[0][0].shots for seed in range(60)]

    assert first.count(strong.shots) > first.count(weak.shots) > 0


def _by_date(units: tuple[Unit, ...]) -> list[Unit]:
    return sorted(units, key=lambda unit: int(unit.extra[0].split("-")[1]))


def test_a_theme_leaves_the_run_of_faces_its_pictures_and_its_last_photo():
    """One picture less, and the run would not be in the film at all."""
    cut = _film(sea=(4, 5, 6, 16, 17, 18))
    material = cut.material
    early, late = (
        Theme(tuple(f"shot-{n}" for n in days), tuple(key for n in days for key in _all_of(n)))
        for days in ((4, 5, 6), (16, 17, 18))
    )
    faces = FacesInTime(material.extras[:3], "shot-18", {})
    material = replace(material, themes=(early, late), faces=faces)
    step = DynamicStep(cut.seed, (), material, orientation="portrait")

    plan = step.plan(replace(cut, material=material))
    shown = {row.asset_id for unit in plan.units for row in unit.pictures}

    assert {key for one in plan.passages for key in one.shots} >= {"shot-4", "shot-16"}
    assert not shown & {"shot-18", *(row.asset_id for row in faces.pictures)}
    assert all("shot-18" not in passage.shots for passage in plan.passages)


def _film_that_fades(hours, places) -> tuple[SettledCut, list[AssemblyClip]]:
    """A `smart` film of shots this many hours apart: as the plan reads it, and the render."""
    at = [_START + timedelta(hours=passed) for passed in accumulate(hours)]
    clips = [
        AssemblyClip(
            Path(),
            5.0,
            asset_id=f"shot-{n}",
            captured_at=taken.replace(tzinfo=UTC).isoformat(),
            date=taken.isoformat(),
            latitude=place and place[0],
            longitude=place and place[1],
        )
        for n, (taken, place) in enumerate(zip(at, places, strict=True))
    ]
    overlaps = join_overlaps([clip_facts(clip) for clip in clips], "smart", 0.5)
    shots = tuple(
        CutShot(clip.asset_id, 5.0, taken_at=taken, place=place, overlap_after=overlap)
        for clip, taken, place, overlap in zip(clips, at, places, overlaps, strict=True)
    )
    return SettledCut(shots, 12.0, beat_seconds=0.5, smart_fade=0.5), clips


@pytest.mark.parametrize(
    "passages",
    [
        [("shot-1", "shot-4")],
        [("shot-2", "shot-3", "shot-6")],
        [("shot-0", "shot-7")],
        [("shot-0", "shot-2"), ("shot-4", "shot-5", "shot-6")],
        [("shot-5", "shot-7"), ("shot-1", "shot-4")],
    ],
)
def test_plan_and_render_fade_alike_once_the_shots_of_a_theme_have_moved(passages):
    # In one moment, later that day, the next day; and in two places far apart, or nobody knows.
    here, away = (50.0, 4.0), (51.0, 5.0)
    cut, clips = _film_that_fades(
        (0, 0.1, 3, 20, 0.1, 30, 2, 0.1, 40), (here, here, away, None, away, here, here, away, here)
    )
    placed = tuple(Passage(shots) for shots in passages)

    planned = arranged(cut, placed)
    groups = tuple(
        Unit(
            GROUP,
            effect="wall",
            pictures=(Picture("other", "extra"),),
            at=BEFORE,
            anchor=passage.shots[-1],
        )
        for passage in placed
    )
    rendered, _ = _with_passages(clips, DynamicPlan(groups, 7, 0.5, passages=placed))

    assert _order(planned) == [clip.asset_id for clip in rendered]
    fades = join_overlaps([clip_facts(clip) for clip in rendered], "smart", 0.5)
    assert [shot.overlap_after for shot in planned.shots] == fades
    # The last of these runs over days: a film that fades there still does.
    assert max(fades) == 1.0


def test_a_film_that_fades_by_its_shots_has_themed_moments_too():
    by_date = _film()
    fades = join_overlaps([ShotFacts(shot.taken_at) for shot in by_date.shots], "smart", 0.5)
    shots = tuple(
        replace(shot, overlap_after=fade) for shot, fade in zip(by_date.shots, fades, strict=True)
    )
    cut = replace(by_date, shots=shots, smart_fade=0.5)

    (passage,), units = themed_passages(cut, "portrait")

    assert units
    # Shots of one theme count as one moment, and the film no longer fades between them.
    there = {shot.asset_id: shot for shot in arranged(cut, (passage,)).shots}
    assert [there[key].overlap_after for key in passage.shots] == [0.0, 0.0, 1.0]


def test_a_theme_the_film_cannot_afford_never_rearranges_a_cut():
    from immich_memories.analysis.dynamic.render_budget import RenderBudget

    cut = _film()
    step = DynamicStep(
        7,
        material=cut.material,
        orientation="portrait",
        budget=lambda _cut: RenderBudget(0.0, 2, 1.0, None),
    )
    plan = step.plan(cut)
    assert (plan.passages, plan.units) == ((), ())
