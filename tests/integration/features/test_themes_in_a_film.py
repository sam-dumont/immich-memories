"""Themed moments in finished films: shots of one subject that follow each other, with a group.

Each film is a whole `generate` on the fixture library. Its captions are the test's own: on a
few days apart every picture says the same thing, and nothing else is said twice.
"""

from __future__ import annotations

from collections.abc import Iterator
from itertools import combinations, pairwise
from pathlib import Path

import numpy as np
import pytest

from immich_memories.analysis.dynamic.group_places import SPARE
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
    click_track,
)
from tests.integration.features.theme_films import (
    _CAPTIONS,
    _FADES,
    Film,
    _by_date,
    _group_of,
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
def test_shots_of_a_subject_that_follow_each_other_are_a_moment(film: Film, orientation: str):
    made = film() if orientation == "portrait" else film("--orientation", orientation)
    assert made.plan.passages, made.result.explain()
    passage = made.plan.passages[0]
    lake = {key for key, said in _CAPTIONS.items() if "lake" in said}
    group = next(
        unit for unit in made.plan.units if set(unit.extra) & lake and unit.kind == "group"
    )

    assert set(passage.shots) <= lake
    assert len({_CAPTIONS[key] for key in group.extra}) == 1
    # The film keeps the order it was chosen in, and plays in it.
    assert in_place(_by_date(made), passage) == _by_date(made)
    _plays_in_the_order_planned(made)
    assert made.shows(group)
    assert "themed moments are left out" not in made.result.stdout + made.result.stderr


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
    """The film fades into the moment and out of it, not inside."""
    song = tmp_path / "song.wav"
    clicks = click_track(song, bpm=96, seconds=150)
    # Only the stills have known colours. Leave out the clips of the lake so both
    # edges of the passage are changes between two colours we can measure.
    clips = [p.asset_id for p in LIBRARY if p.is_video and "lake" in _CAPTIONS[p.asset_id]]
    made = film(*_FADES, *(arg for key in clips for arg in ("--exclude", key)), music=song)
    assert made.plan.passages, made.result.explain()
    passage = made.plan.passages[0]
    group = _group_of(made, passage)

    _plays_in_the_order_planned(made)
    assert made.shows(group)
    order = in_place(_by_date(made), passage) or []
    first, last = (order.index(passage.shots[n]) for n in (0, -1))
    assert first > 0
    into, out = (order[n : n + 2] for n in (first - 1, last))
    # Beside the group's own photo the film shows the group, not the photo.
    alone = COLOURS.keys() - set(group.chosen)
    inside = [pair for pair in pairwise(passage.shots[:-1]) if set(pair) <= alone]
    assert inside
    # Colours repeat by date: the moment's own changes come in the seconds before its group.
    since = made.starts_at(group) - 15
    assert max(_frames_mixed(made, *pair, later_than=since) for pair in inside) <= 1
    around = [pair for pair in (into, out) if len(pair) == 2 and set(pair) <= alone]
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
    """For how many frames around their join the film looks like neither of two stills.

    Measured against the frames a second before and after: between two greens, a name of a colour
    says nothing."""
    around = made.around_cut(before, after, later_than=later_than).astype(np.float32)
    apart = [np.abs(around - around[end]).mean(axis=(1, 2, 3)) for end in (0, -1)]
    return int((np.minimum(*apart) > 6).sum())


def _plays_in_the_order_planned(made: FilmSlice) -> None:
    assert len(_seconds_in_order(made)) >= 5
