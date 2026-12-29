"""Films that go strictly by date, and the days written around a themed moment."""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import replace
from itertools import product
from pathlib import Path

import numpy as np
import pytest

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
    FilmSlice,
    make_film,
    slice_library,
)
from tests.integration.features.theme_films import (
    _DESCRIBED,
    _LAKE_DAYS,
    Film,
    _by_date,
    _library_says,
    _seconds_in_order,
    films_of_a_month,
)

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")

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


@pytest.fixture(scope="module")
def film(
    tmp_path_factory: pytest.TempPathFactory,
    fake_immich: FakeImmichServer,
    outbound_trap: OutboundTrap,
) -> Iterator[Film]:
    with films_of_a_month(tmp_path_factory, fake_immich, outbound_trap) as made:
        yield made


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
