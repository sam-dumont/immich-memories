"""Themed moments in finished films: a shot that leaves its place by date, and the films without.

Each film is a whole `generate` on the fixture library. Its captions are the test's own: on a
few days apart every picture says the same thing, and nothing else is said twice.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import ExitStack
from dataclasses import replace
from itertools import combinations, product
from pathlib import Path

import numpy as np
import pytest

from immich_memories.analysis.dynamic.many_pictures import SPARE
from immich_memories.analysis.dynamic.passages import in_place
from immich_memories.analysis.dynamic.units import Unit
from tests.e2e.fake_immich import FakeImmichServer
from tests.e2e.fake_library import LIBRARY, _utc
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.film_probe import (
    CAPTION_CONTRAST,
    differing_columns,
    grey_frame,
)
from tests.integration.features.film_slice import (
    _FPS,
    COLOURS,
    FilmSlice,
    _frames,
    colour_share,
    make_film,
    slice_library,
)
from tests.integration.features.theme_films import (
    _CAPTIONS,
    _DESCRIBED,
    _LAKE_DAYS,
    _MONTH,
    _library_says,
)

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")

_DAY = {picture.asset_id: picture.local_at[:10] for picture in LIBRARY}
# Two months the library has nothing of: a subject on three days of April, and once more a few
# days into May.
_LAKE_IN_APRIL_AND_MAY = ("04-12", "04-18", "04-25", "05-04")
_OTHER_DAYS = ("04-04", "04-08", "04-15", "04-22", "04-28", "05-01", "05-07", "05-10")
_SPRING = tuple(
    replace(
        source,
        asset_id=f"spring-{day}-{time}",
        filename=f"spring-{day}-{time}.jpg",
        taken_at=_utc(f"2025-{day}T{time[:2]}:{time[2:]}:00"),
        scene=f"spring-{day}-{time}",
        source_id=source.asset_id,
        # Copied from days all over the map: apart, no two would be of one outing.
        place=None,
        is_favorite=time == "1100",
        story_key=None,
        drop_reason=None,
    )
    for at_the_lake in (True, False)
    for (time, day), source in zip(
        # Three outings a day at the lake, two with more than one picture, copied from days outdoors:
        # those taken together land on different days.
        product(("0900", "0925", "1100", "1125", "1600"), _LAKE_IN_APRIL_AND_MAY)
        if at_the_lake
        else product([f"{hour:02d}00" for hour in range(9, 17, 2)], _OTHER_DAYS),
        [
            picture
            for picture in LIBRARY
            if not picture.is_video
            and picture.width >= 960
            and (picture.local_at[:10] in _LAKE_DAYS) == at_the_lake
        ],
        strict=False,
    )
)
_TWO_MONTHS = (
    "--start", "2025-04-01", "--end", "2025-05-12",
    "--duration", "90", "--include-photos", "--orientation", "portrait",
)  # fmt: skip
_IN_TWO_MONTHS = {
    picture.asset_id: "a kayak on a lake beside a jetty"
    if picture.local_at[5:10] in _LAKE_IN_APRIL_AND_MAY
    else f"scene {n}"
    for n, picture in enumerate((*LIBRARY, *_SPRING))
}
Film = Callable[..., FilmSlice]


@pytest.fixture(scope="module")
def film(
    tmp_path_factory: pytest.TempPathFactory,
    fake_immich: FakeImmichServer,
    outbound_trap: OutboundTrap,
) -> Iterator[Film]:
    made: dict[tuple[str, ...], FilmSlice] = {}
    libraries = ExitStack()

    def of(*args: str, captions: bool = True, alike: tuple[str, ...] = ()) -> FilmSlice:
        key = (*args, str(captions), *alike)
        if key not in made:
            root = tmp_path_factory.mktemp("themes")
            server = libraries.enter_context(slice_library(root, fake_immich))
            made[key] = make_film(
                root, server, *_MONTH, *args,
                effects=_DESCRIBED,
                env=_library_says(outbound_trap, _CAPTIONS if captions else {}, alike),
            )  # fmt: skip
        return made[key]

    with libraries:
        yield of


def _by_date(made: FilmSlice) -> list[str]:
    return [row["asset_id"] for row in made.cut["carriers"]]


@pytest.mark.feature("photos.themes")
@pytest.mark.parametrize("orientation", ["portrait", "landscape"])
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
def test_strictly_by_date_every_shot_keeps_its_place(film: Film):
    made = film("--no-themes")

    assert not made.plan.passages
    # The other effects stay.
    assert made.plan.units


@pytest.mark.feature("photos.themes")
def test_a_library_nobody_described_is_filmed_by_date_and_says_so(film: Film):
    made = film(captions=False)

    assert not made.plan.passages
    assert "no subject to stop at" in made.result.stdout + made.result.stderr


@pytest.mark.feature("photos.themes")
def test_no_day_is_written_during_a_themed_moment_and_it_comes_back_after(
    tmp_path: Path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap
):
    """The moment stands just after May's card, with shots of April in it."""
    with slice_library(tmp_path, fake_immich, more=_SPRING) as server:
        made = make_film(
            tmp_path, server, *_TWO_MONTHS,
            effects=_DESCRIBED, env=_library_says(outbound_trap, _IN_TWO_MONTHS),
        )  # fmt: skip
    assert made.plan.passages, _by_date(made)
    [passage] = made.plan.passages
    order = in_place(_by_date(made), passage) or []
    may = [key for key in order if key.startswith("spring-05")]
    assert passage.shots[-1] in may[:3], (order, passage)
    assert passage.shots[0].startswith("spring-04")
    after = order[order.index(passage.shots[-1]) + 1]

    seconds = _seconds_in_order(made)
    inside = [key for key in passage.shots if key in seconds]
    assert inside
    assert not [key for key in inside if _writes_a_day(made.film, seconds[key])]
    assert _writes_a_day(made.film, seconds[after])
    # Its group says no day either: the film shows the drawing with nothing on it.
    [group] = [unit for unit in made.plan.units if unit.anchor in passage.shots]
    assert made.shows(group)
    stands = made.starts_at(group) + 0.6 * _seconds_of(made, group)
    band = "iw/2:ih/8:iw/2:7*ih/8"
    film = grey_frame(made.film, stands, band=band)
    drawing = grey_frame(
        made.drawings / f"{group.key}.mp4", 0.6 * _seconds_of(made, group), band=band
    )
    assert differing_columns(film, drawing) == 0


def _seconds_of(made: FilmSlice, group: Unit) -> float:
    return json.loads((made.drawings / f"{group.key}.json").read_text())["seconds"]


def _writes_a_day(film: Path, starts: float) -> bool:
    """Whether the corner of the day has letters on a still of one flat colour."""
    corner = np.frombuffer(
        grey_frame(film, starts + 1.2, band="iw/2:ih/8:iw/2:7*ih/8"), np.uint8
    ).astype(int)
    return bool((abs(corner - np.median(corner)) > CAPTION_CONTRAST).mean() > 0.002)


def _plays_in_the_order_planned(made: FilmSlice) -> None:
    assert len(_seconds_in_order(made)) >= 5


def _seconds_in_order(made: FilmSlice) -> dict[str, float]:
    """When each still starts, one after the other as the plan has them. Two on one screen have
    half of it."""
    order = _by_date(made)
    for passage in made.plan.passages:
        order = in_place(order, passage) or pytest.fail("the plan names a shot the cut lacks")
    inside = {key for unit in made.plan.units if unit.kind == "group" for key in unit.chosen}
    stills = [key for key in order if key in COLOURS and key not in inside]
    frames, at, seconds = _frames(made.film), 0, {}
    for key in stills:
        at = next((n for n in range(at, len(frames)) if colour_share(frames[n], key) > 0.4), -1)
        assert at >= 0, f"{key} doesn't play in its place"
        seconds[key] = at / _FPS
    return seconds


def _plays_at(made: FilmSlice, asset_id: str) -> float:
    """The first second of the film this still has most of the screen."""
    for number, frame in enumerate(_frames(made.film)):
        if colour_share(frame, asset_id) > 0.5:
            return number / _FPS
    raise AssertionError(f"the film never shows {asset_id}")
