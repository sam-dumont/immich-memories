"""Themed moments in finished films: a shot that leaves its place by date, and the films without.

Each film is a whole `generate` on the fixture library. Its captions are the test's own: on a
few days apart every picture says the same thing, and nothing else is said twice.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from itertools import combinations, pairwise
from pathlib import Path

import pytest

from immich_memories.analysis.dynamic.many_pictures import SPARE
from immich_memories.analysis.dynamic.passages import in_place
from tests.e2e.fake_immich import FakeImmichServer
from tests.e2e.fake_library import LIBRARY
from tests.features.cli_harness import OutboundTrap, film_facts
from tests.integration.features.film_probe import (
    loudness,
)
from tests.integration.features.film_slice import (
    _FPS,
    COLOURS,
    FilmSlice,
    _frames,
    click_track,
    colour_share,
)
from tests.integration.features.theme_films import (
    _CAPTIONS,
    _FADES,
    Film,
    _by_date,
    _seconds_in_order,
    films_of_a_month,
)

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")

_DAY = {picture.asset_id: picture.local_at[:10] for picture in LIBRARY}


@pytest.fixture(scope="module")
def film(
    tmp_path_factory: pytest.TempPathFactory,
    fake_immich: FakeImmichServer,
    outbound_trap: OutboundTrap,
) -> Iterator[Film]:
    with films_of_a_month(tmp_path_factory, fake_immich, outbound_trap) as made:
        yield made


@pytest.mark.feature("photos.themes")
@pytest.mark.parametrize("orientation", ["portrait", "landscape", "square"])
def test_the_shots_of_a_subject_play_together_and_the_dates_go_on(film: Film, orientation: str):
    made = film() if orientation == "portrait" else film("--orientation", orientation)
    assert made.plan.passages, made.result.explain()
    passage = made.plan.passages[0]
    lake = {key for key, said in _CAPTIONS.items() if "lake" in said}
    [group] = [unit for unit in made.plan.units if set(unit.extra) & lake and unit.kind == "group"][
        :1
    ]

    assert set(passage.shots) <= lake
    assert len({_CAPTIONS[key] for key in group.extra}) == 1
    # Most of them left their place by date: something from a later day now plays before them.
    # A still can be recognised in the film if no other has its colour; a video keeps its own
    # pictures.
    order = _by_date(made)
    seen = Counter(COLOURS[key] for key in order if key in COLOURS)
    alone = [key for key in order if key in COLOURS and seen[COLOURS[key]] == 1]
    last = order.index(passage.shots[-1])
    pairs = [
        (shot, key)
        for shot in passage.shots[:-1]
        for key in order[order.index(shot) + 1 : last]
        if {shot, key} <= set(alone) and key not in passage.shots
    ]
    assert pairs, "nothing left its place by date"
    moved, stayed = pairs[0]
    assert _plays_at(made, moved) > _plays_at(made, stayed)
    assert made.shows(group)
    assert "themed moments are left out" not in made.result.stdout + made.result.stderr
    _plays_in_the_order_planned(made)


@pytest.mark.feature("photos.themes")
def test_two_views_of_one_scene_on_one_day_are_never_both_in_a_group(film: Film):
    """The film shows two pictures of one day in its groups; then the same two look alike."""
    pair = next(
        pair
        for pair in combinations(sorted(_in_groups(film())), 2)
        if len({_DAY[key] for key in pair}) == 1
    )

    made = film(alike=pair)

    assert made.plan.passages
    assert not set(pair) <= _in_groups(made)


@pytest.mark.feature("photos.themes")
def test_a_theme_shows_a_place_again_as_it_was_on_another_day(film: Film):
    """A picture of its group looks like a shot of the film from another day: no other group may
    show it, and the finished film does."""
    first = film()
    shots = first.plan.passages[0].shots
    pair = next(
        (shot, key)
        for shot in shots
        for key in sorted(_in_groups(first))
        if "lake" in _CAPTIONS[key] and _DAY[key] != _DAY[shot]
    )

    made = film(alike=pair)

    offered = {row["asset_id"] for row in made.cut["group_material"].get("of_themes", ())}
    [group] = [unit for unit in made.plan.units if set(unit.extra) & offered]
    assert made.shows(group)
    said = made.result.stdout + made.result.stderr
    assert "pictures are left out" not in said and "moments are left out" not in said


def _in_groups(made: FilmSlice) -> set[str]:
    """The pictures the film shows only in its groups."""
    groups = [unit for unit in made.plan.units if unit.kind == "group"]
    return {
        row.asset_id
        for unit in groups
        for row in unit.pictures
        if row.role == "extra" and not row.options.get(SPARE)
    }


@pytest.mark.feature("photos.themes")
def test_a_film_that_fades_has_its_themed_moment_in_time_with_its_song(film: Film, tmp_path: Path):
    """`smart` joins what stands side by side: once the shots of a theme have moved, that is
    other shots than before. The film fades into the moment and out of it, not inside."""
    song = tmp_path / "song.wav"
    clicks = click_track(song, bpm=96, seconds=150)
    made = film(*_FADES, music=song)
    assert made.plan.passages, made.result.explain()
    passage = made.plan.passages[0]
    [group] = [unit for unit in made.plan.units if unit.anchor in passage.shots]

    _plays_in_the_order_planned(made)
    assert made.shows(group)
    order = in_place(_by_date(made), passage) or []
    first, last = (order.index(passage.shots[n]) for n in (0, -1))
    assert first > 0
    into, out = (order[n : n + 2] for n in (first - 1, last))
    inside = [pair for pair in pairwise(passage.shots[:-1]) if set(pair) <= COLOURS.keys()]
    assert inside
    # Colours repeat by date: the moment's own changes come in the seconds before its group.
    since = made.starts_at(group) - 15
    assert max(_frames_mixed(made, *pair, later_than=since) for pair in inside) <= 1
    around = [pair for pair in (into, out) if len(pair) == 2 and set(pair) <= COLOURS.keys()]
    assert around
    mixed = [_frames_mixed(made, *pair, later_than=since) for pair in around]
    assert min(mixed) >= _FPS // 3, around

    # Picture and sound end together, and the pictures of the group come in on the song's beat.
    facts = film_facts(made.film)
    assert facts.duration == pytest.approx(made.seconds, abs=0.1)
    assert loudness(made.film, made.seconds - 6, made.seconds - 3)[1] > -40
    come = [at for at in made.enters_at(group) if at > made.starts_at(group) + 0.5]
    off = [min(abs(at - click) for click in clicks) for at in come]
    assert come and max(off) < 0.09, (come, off)


def _frames_mixed(made: FilmSlice, before: str, after: str, *, later_than: float) -> int:
    """For how many frames around their join neither of two stills is on screen as it is."""
    around = made.around_cut(before, after, later_than=later_than)
    return sum(max(colour_share(f, before), colour_share(f, after)) < 0.3 for f in around)


def _plays_in_the_order_planned(made: FilmSlice) -> None:
    assert len(_seconds_in_order(made)) >= 5


def _plays_at(made: FilmSlice, asset_id: str) -> float:
    """The first second of the film this still has most of the screen."""
    for number, frame in enumerate(_frames(made.film)):
        if colour_share(frame, asset_id) > 0.5:
            return number / _FPS
    raise AssertionError(f"the film never shows {asset_id}")
