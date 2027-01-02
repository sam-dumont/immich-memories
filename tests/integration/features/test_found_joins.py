"""The joins that need two particular shots, from what a finder says to the finished file.

The child has a finder that knows the fixture library: each still has a square
in its middle, which stands for the opening. Everything after it is the app's own.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from immich_memories.processing.drawn_joins import CROSSING, OPENING
from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.film_slice import (
    COLOURS,
    FilmSlice,
    make_film,
    slice_library,
    stretches_apart,
)

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")

_YEAR = ("--memory-type", "year_in_review", "--year", "2025", "--include-photos")
_APART = 90
_FINDER = f"""
from itertools import pairwise

from immich_memories.analysis.dynamic import found_joins, step
from tests.e2e.fake_library import LIBRARY

COLOURS = {COLOURS!r}
WINDOW = [(0.3, 0.34), (0.7, 0.34), (0.7, 0.66), (0.3, 0.66)]
LEVEL = (0.5, 0.5)


def apart(two):
    # Whether nobody takes one still's colour for the other's.
    ends = [COLOURS.get(asset_id) for asset_id in two]
    return all(ends) and max(abs(a - b) for a, b in zip(*ends)) > {_APART}


def in_the_middle(cut):
    # The window is in the middle. A portrait crops around its faces and may cut the window off.
    clear = {{p.asset_id for p in LIBRARY if not p.is_video and not p.faces and not p.portrait}}
    for before, after in pairwise(cut.shots):
        two = before.asset_id, after.asset_id
        if before.asset_id in clear and apart(two):
            yield found_joins.through_an_opening(*two, WINDOW, (LEVEL, LEVEL), 4.0)


def across_a_video(cut):
    # A pole from right to left, a third of a second on each side of the cut: the video has to
    # go on for so long after what the film shows of it, and be wide: beside an upright one the pole
    # would leave the picture on the screen, and hide nothing.
    track = [(-10, (1.1, 1.1), (1.2, 1.2)), (10, (-0.2, -0.2), (-0.1, -0.1))]
    for before, after in pairwise(cut.shots):
        goes_on = before.moving and before.facts["raw_seconds"] - before.facts["end_time"] > 0.5
        if goes_on and cut.look(before.asset_id).aspect > 1:
            yield found_joins.behind_what_crosses(before.asset_id, after.asset_id, track)


found_joins._APART = 0.0
found_joins._FINDERS = {{"found": lambda _film: WHICH}}
step._MAKERS = (found_joins.found_joins,)
"""
_NOWHERE = """
from immich_memories.analysis.dynamic import step

step._MAKERS = ()
"""


@pytest.fixture(scope="module")
def library(
    tmp_path_factory: pytest.TempPathFactory, fake_immich: FakeImmichServer
) -> Iterator[FakeImmichServer]:
    # Large enough to be cropped: only a photo that fills the frame can be walked into.
    root = tmp_path_factory.mktemp("library")
    with slice_library(root, fake_immich, marked=True, times=2) as server:
        yield server


def _goes_over(film: FilmSlice, before: str, after: str) -> bool:
    """Beside the squares, the screen goes from one still's colour to the other's over several
    frames. A straight cut, which is what a join that fails plays as, has none between."""
    frames = film.around_cut(before, after, 1.9)
    high, wide = frames.shape[1:3]
    beside = frames[:, high * 45 // 100 : high * 55 // 100, wide // 25 : wide // 10]
    seen = beside.mean(axis=(1, 2))
    way = seen[-1] - seen[0]
    there = (seen - seen[0]) @ way / (way @ way)
    return int(((there > 0.05) & (there < 0.95)).sum()) >= 3


@pytest.mark.feature("render.found-joins")
def test_each_join_through_a_picture_is_in_the_film_and_there_again_when_it_is_made_again(
    tmp_path, library, outbound_trap: OutboundTrap
):
    finder = _FINDER.replace("WHICH", "in_the_middle")
    asked = (*_YEAR, "--duration", "75")
    # A film goes through an opening only where both photos fill the frame.
    env = outbound_trap.env() | {
        "IMMICH_MEMORIES_DEFAULTS__SCALE_MODE": "crop",
        "IMMICH_MEMORIES_EFFECTS__LEVEL": "heavy",
    }

    film = make_film(tmp_path, library, *asked, effects=finder, env=env)

    assert {unit.effect for unit in film.plan.units} == {OPENING}
    for shown in (film, film.again()):
        missing = [u.effect for u in film.plan.units if not _goes_over(shown, *u.chosen)]
        assert not missing, f"{missing}: {shown.result.explain()}"


@pytest.mark.feature("render.found-joins")
def test_a_join_behind_what_crosses_a_video_is_in_the_film_and_takes_no_time(
    tmp_path, library, outbound_trap: OutboundTrap
):
    asked = (*_YEAR, "--duration", "75")
    plain, joined = (
        make_film(
            tmp_path / name,
            library,
            *asked,
            effects=effects,
            env=outbound_trap.env() | {"IMMICH_MEMORIES_EFFECTS__LEVEL": "heavy"},
        )
        for name, effects in (
            ("plain", _NOWHERE),
            ("joined", _FINDER.replace("WHICH", "across_a_video")),
        )
    )

    assert [unit.effect for unit in joined.plan.units] == [CROSSING]
    assert abs(plain.seconds - joined.seconds) < 0.05
    # The two films are the same but for the join, which is less than a second.
    stretches = stretches_apart(plain.film, joined.film, 8.0)
    said = [line for line in joined.result.output.splitlines() if "cut plainly" in line]
    assert len(stretches) == 1, (stretches, said)
    assert 0.1 < stretches[0][1] - stretches[0][0] < 1.0, stretches


@pytest.mark.feature("render.found-joins")
def test_no_film_has_one_that_is_not_ready(tmp_path, library, outbound_trap: OutboundTrap):
    looks = _FINDER.replace("WHICH", "in_the_middle").replace('"found"', repr(OPENING))

    film = make_film(
        tmp_path,
        library,
        *_YEAR,
        "--duration",
        "30",
        effects=looks,
        env=outbound_trap.env() | {"IMMICH_MEMORIES_EFFECTS__LEVEL": "heavy"},
    )

    assert not film.plan.units
