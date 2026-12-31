"""Groups beside what else a film has: a video, a card, the song's beat, a replaced shot."""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from immich_memories.analysis.dynamic.group_times import OPENS
from immich_memories.analysis.dynamic.units import Unit
from tests.e2e.fake_immich import FakeImmichServer
from tests.e2e.fake_library import LIBRARY
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.film_slice import (
    FilmSlice,
    click_track,
    make_film,
    slice_library,
)
from tests.integration.features.group_films import (
    _FILM,
    _ONLY,
    _assert_plays,
    _edited,
    _frame,
    _full_screen,
    _groups,
    _replaceable,
)

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")


# WHY: the seed also draws where a group stands. Some films need one beside a certain shot: of the
# photos this is true for, the one with the most pictures around it is the only place there is.
_STANDS = """
every_place = many_pictures._places


def _places(cut):
    places = [
        place for place in every_place(cut)
        if place.shot and {where}
    ]
    return [max(places, key=lambda place: len(place.extras))]


many_pictures._places = _places
many_pictures._times = lambda cut: [_places(cut)[0].start]
"""


_AFTER_A_CARD = _STANDS.format(where="cut.shots[place.shot].card")


_AFTER_A_PHOTO_WITH_ANOTHER = _STANDS.format(
    where="cut.shots[place.shot - 1].facts.get('moment_alternatives')"
    " and not cut.shots[place.shot - 1].slot and not cut.shots[place.shot - 1].moving"
)


# Every group around a photo with another still of its own moment, which can take its place.
_AROUND_PHOTOS_WITH_ANOTHER = """
every_place = many_pictures._places


def _places(cut):
    def others(place):
        shot = cut.shots[place.shot]
        return () if shot.slot else shot.facts.get("moment_alternatives") or ()

    return [p for p in every_place(cut) if any("clip" not in key for key in others(p))]


many_pictures._places = _places
"""


_AFTER_A_VIDEO = _STANDS.format(where="cut.shots[place.shot - 1].moving")


# WHY: walls and clouds look back, and the seed might draw kinds that don't.
_A_GRID_AND_ANOTHER = """
from immich_memories.analysis.dynamic import many_pictures
many_pictures._turns = lambda seed, **_: [[("mosaic", "wall")], [("cloud", "carousel")]]
"""


# The day of the library with pictures from noon to night, none of them starred.
_FULL_DAY = "2025-07-26"


def _detail(frame: np.ndarray) -> float:
    """How much of a frame differs from the pixel beside it."""
    return float((np.abs(np.diff(frame, axis=1)).max(axis=2) > 8).mean())


@pytest.mark.feature("photos.groups")
def test_a_video_plays_on_right_before_a_group(
    tmp_path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap
):
    with slice_library(tmp_path, fake_immich) as server:
        made = make_film(
            tmp_path, server, *_FILM, "--orientation", "portrait",
            effects=_ONLY.format(kind="large_and_small") + _AFTER_A_VIDEO, env=outbound_trap.env(),
        )  # fmt: skip

    (unit,) = _groups(made)
    _assert_plays(made, unit)
    video = _beside(made, unit)["before"]
    assert video["kind"] == "video"
    start = made.starts_at(unit)
    # Every still here is one flat colour, whose caption is a hundredth of the frame at most: only
    # a video has detail. The group opens on its photo alone.
    assert _detail(_frame(made, start - video["seconds"] / 2)) > 0.05
    assert _detail(_frame(made, start + 0.5)) < 0.05


@pytest.mark.feature("photos.groups")
def test_a_group_plays_right_after_a_trips_card(
    tmp_path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap
):
    trip = ("--memory-type", "trip", "--year", LIBRARY[0].taken_at[:4], "--trip-index", "1")
    with slice_library(tmp_path, fake_immich) as server:
        made = make_film(
            tmp_path, server, *trip, "--duration", "90", "--include-photos",
            "--orientation", "portrait",
            effects=_ONLY.format(kind="large_and_small") + _AFTER_A_CARD, env=outbound_trap.env(),
        )  # fmt: skip

    for unit in _groups(made):
        assert len({row.asset_id for row in unit.pictures}) == len(unit.pictures)
        _assert_plays(made, unit)
    # The card plays right before the group opens: white words, and no photo here has any white.
    first = min(map(made.starts_at, _groups(made)))
    assert (_frame(made, first - 1.0).min(axis=2) > 200).sum() >= 20


@pytest.mark.feature("photos.groups")
def test_a_film_of_one_day_shows_pictures_from_before_the_shots_beside_its_groups(
    tmp_path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap
):
    """The step that looks for pictures, the plan and the render must all call it one event: a
    render that didn't would throw these groups out."""
    day = ("--memory-type", "special_day", "--day", _FULL_DAY)
    with slice_library(tmp_path, fake_immich) as server:
        made = make_film(
            tmp_path, server, *day, "--duration", "60", "--include-photos",
            "--orientation", "portrait",
            effects=_A_GRID_AND_ANOTHER, env=outbound_trap.env(),
        )  # fmt: skip

    taken = {picture.asset_id: picture.taken_at for picture in LIBRARY}
    rows = [row["asset_id"] for row in made.cut["carriers"]]
    from_before = 0
    for unit in _groups(made):
        first = min(rows.index(key) for key in unit.chosen)
        neighbour = taken[rows[first - 1]] if first else ""
        from_before += sum(taken[key] < neighbour for key in unit.extra)
        _assert_plays(made, unit)
    assert from_before


@pytest.mark.feature("photos.groups")
def test_the_pictures_of_a_group_come_in_on_the_beat_of_the_song(
    tmp_path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap
):
    song = tmp_path / "song.wav"
    clicks = click_track(song, bpm=96, seconds=150)
    with slice_library(tmp_path, fake_immich) as server:
        made = make_film(
            tmp_path, server, *_FILM, "--orientation", "portrait",
            effects=_ONLY.format(kind="mosaic"), music=song, env=outbound_trap.env(),
        )  # fmt: skip

    for unit in _groups(made):
        _assert_plays(made, unit)
        # The first picture may open the group during its join; the others come in later.
        come = [at for at in made.enters_at(unit) if at > made.starts_at(unit) + 0.5]
        assert len(set(come)) > 1
        off = [min(abs(at - click) for click in clicks) for at in come]
        assert max(off) < 0.09, (come, off)


def _beside(made: FilmSlice, unit: Unit) -> dict[str, dict]:
    """The shots of the cut right before and right after a group."""
    rows = made.cut["carriers"]
    at = [n for n, row in enumerate(rows) if row["asset_id"] in unit.chosen]
    near = {"before": min(at) - 1, "after": max(at) + 1}
    return {side: rows[n] for side, n in near.items() if 0 <= n < len(rows)}


@pytest.mark.feature("photos.groups")
def test_a_group_whose_own_photo_was_replaced_gives_way_to_plain_shots(
    tmp_path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap
):
    long_one = (*_FILM, "--duration", "120", "--orientation", "portrait")
    with slice_library(tmp_path, fake_immich) as server:
        made = make_film(
            tmp_path, server, *long_one,
            effects=_ONLY.format(kind="mosaic") + _AROUND_PHOTOS_WITH_ANOTHER,
            env=outbound_trap.env(),
        )  # fmt: skip
        (unit,) = _groups(made)
        own = [row for row in made.cut["carriers"] if row["asset_id"] in unit.chosen]
        old, new = next(_replaceable(made, own))

        edited = _edited(made, {old: new})

    # Looked for as the first film drew it: this one drew none.
    assert not replace(edited, drawings=made.drawings).shows(unit)


@pytest.mark.feature("photos.groups")
def test_a_replaced_shot_beside_a_group_leaves_the_group_in_the_film(
    tmp_path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap
):
    with slice_library(tmp_path, fake_immich) as server:
        made = make_film(
            tmp_path, server, *_FILM, "--orientation", "portrait",
            effects=_ONLY.format(kind="large_and_small") + _AFTER_A_PHOTO_WITH_ANOTHER,
            env=outbound_trap.env(),
        )  # fmt: skip
        (unit,) = _groups(made)
        old, new = next(
            pair
            for pair in _replaceable(made, [_beside(made, unit)["before"]])
            if pair[1] not in unit.extra
        )

        edited = _edited(made, {old: new})

    _assert_plays(edited, unit)
    assert len(edited.around_cut(new, _full_screen(unit).get(OPENS) or unit.chosen[0]))
