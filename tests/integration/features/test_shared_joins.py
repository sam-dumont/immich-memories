"""The film's own joins, from the settled cut to the finished file.

The app puts one on a cut about every 18 seconds, which is few in a short film. So the child
asks for one at every cut, each kind in turn; everything after that is the app's own. One test
leaves the choice to the app.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, replace

import numpy as np
import pytest

from immich_memories.analysis.dynamic.units import JOIN, Unit
from immich_memories.processing.drawn_joins import COLOUR, DRAWN_JOINS, INSET, PUNCH, WHIP
from tests.e2e.fake_immich import FakeImmichServer
from tests.e2e.fake_library import ALL_PICTURES, Picture, Place, _utc
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.film_slice import (
    COLOURS,
    FilmSlice,
    click_track,
    colour_share,
    make_film,
    mark_share,
    slice_library,
)

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")

_YEAR = ("--memory-type", "year_in_review", "--year", "2025", "--include-photos")
_TRIP = ("--memory-type", "trip", "--year", "2025", "--trip-index", "1", "--include-photos")

_EVERYWHERE = """
from itertools import pairwise

from immich_memories.analysis.dynamic import step
from immich_memories.analysis.dynamic.units import JOIN, Picture, Unit


class Everywhere:
    switch = None
    extra_pictures = None

    def units(self, cut):
        left = ["colour", "inset", "whip", "punch"]
        for place, (before, after) in enumerate(pairwise(cut.shots)):
            if before.slot or after.slot or after.card or before.overlap_after:
                continue
            # Over a video, nobody knows where a face is.
            fits = [kind for kind in left if kind != "inset" or not before.moving]
            if not fits:
                continue
            left.remove(fits[0])
            left.append(fits[0])
            near = {"video" if shot.moving else "photo" for shot in (before, after)}
            if before.card:
                near.add("card")
            around = [*cut.shots[max(0, place - 1) : place], *cut.shots[place + 2 : place + 3]]
            if any(shot.slot for shot in around):
                near.add("pair")
            options = {
                "seed": place, "side": 1, "tilt": 3.0, "faces": [], "picture": 16 / 9, "following": 16 / 9,
                "beside": sorted(near),
            }
            pictures = (Picture(before.asset_id), Picture(after.asset_id))
            yield Unit(JOIN, pictures, effect=fits[0], options=options)


step._MAKERS = (lambda _film: Everywhere(),)
"""


_NOWHERE = """
from immich_memories.analysis.dynamic import step

step._MAKERS = ()
"""

# WHY: no picture of the library is a close-up. This face covers over half of every photo.
_CLOSE_UPS = """
from dataclasses import replace

from immich_memories.analysis.dynamic.looks import look_of
from immich_memories.analysis.runtime import backend


def _close_up(preview, _faces, caption):
    seen = look_of(preview, ((0.05, 0.02, 0.95, 0.98),), caption)
    return seen and replace(seen, sharpness=200.0)


backend.look_of = _close_up
"""
# A plan from before the planner asked for a free spot.
_PLANNED_ALL_THE_SAME = """
from immich_memories.analysis.dynamic.shared_joins import SharedJoins

SharedJoins._has_room = lambda *_asked: True
"""

# A dive and a swing turn on the cut itself; the other two let the next picture in before it.
TURNS = {PUNCH, WHIP}


@pytest.fixture(scope="module")
def library(
    tmp_path_factory: pytest.TempPathFactory, fake_immich: FakeImmichServer
) -> Iterator[FakeImmichServer]:
    with slice_library(tmp_path_factory.mktemp("library"), fake_immich, marked=True) as server:
        yield server


def _together(frame: np.ndarray, before: str, after: str) -> bool:
    """Both pictures are on this frame in their own colours, side by side: a straight cut has no
    such frame, and a fade mixes them."""
    return min(colour_share(frame, before), colour_share(frame, after)) > 0.06


def _looks_drawn(frames: np.ndarray, before: str, after: str, effect: str) -> bool:
    """`frames` are the second before the change and the one after it."""
    turn = len(frames) // 2
    if effect == PUNCH:
        # The mark of the first picture comes at you just before the cut, and a photo's own move
        # is far slower.
        marks = [mark_share(frame, before) for frame in frames[:turn]]
        return max(marks[-3:]) > 1.5 * float(np.median(marks[:-8])) > 0
    return sum(_together(frame, before, after) for frame in frames) >= (3 if effect == WHIP else 6)


@dataclass(frozen=True, slots=True)
class Seen:
    """One join between two stills whose colours can be told apart, as the film shows it."""

    effect: str
    turns_at: float
    drawn: bool


def _seen(film: FilmSlice, units: Iterable[Unit]) -> list[Seen]:
    """How the film shows these joins, in playback order."""
    seen, at = [], 0.0
    for unit in units:
        before, after = unit.chosen
        colours = COLOURS.get(before), COLOURS.get(after)
        if None in colours or np.abs(np.subtract(*colours)).max() <= 90:
            continue
        frames = film.around_cut(before, after, later_than=at)
        at = film.changes_at(before, after, later_than=at)
        seen.append(Seen(unit.effect or "", at, _looks_drawn(frames, before, after, unit.effect)))
    return seen


def _assert_every_join_is_drawn(film: FilmSlice) -> set[str]:
    # A film of the app's own choosing may have other units too, and those have their own tests.
    seen = _seen(film, [unit for unit in film.plan.units if unit.kind == JOIN])
    assert seen, film.result.explain()
    assert all(join.drawn for join in seen), seen
    return {join.effect for join in seen}


@pytest.mark.feature("render.shared-joins")
def test_each_kind_of_join_is_in_the_film_and_there_again_when_it_is_made_again(
    tmp_path, library, outbound_trap: OutboundTrap
):
    film = make_film(
        tmp_path, library, *_YEAR, "--duration", "75", effects=_EVERYWHERE, env=outbound_trap.env()
    )

    assert _assert_every_join_is_drawn(film) == DRAWN_JOINS
    assert _assert_every_join_is_drawn(film.again()) == DRAWN_JOINS


@pytest.mark.feature("render.shared-joins")
def test_joins_beside_a_card_a_pair_and_a_video_are_drawn(
    tmp_path, library, outbound_trap: OutboundTrap
):
    film = make_film(
        tmp_path, library, *_TRIP, "--duration", "60", effects=_EVERYWHERE, env=outbound_trap.env()
    )

    beside = {near for unit in film.plan.units for near in unit.options["beside"]}
    assert beside >= {"photo", "pair", "card"}, film.plan.units
    _assert_every_join_is_drawn(film)


def _by_the_fjord(source: str, when: str, place: Place) -> Picture:
    """A tall photo of the fixture library, taken on its trip at another moment."""
    [photo] = (picture for picture in ALL_PICTURES if picture.asset_id == source)
    name = f"fjord-{when[8:].replace(':', '')}"
    return replace(
        photo,
        asset_id=name,
        filename=f"{name}.jpg",
        taken_at=_utc(f"{when}:00"),
        scene=f"fjord-{when[8:10]}",
        place=place,
        zone=place.zone,
        source_id=source,
        is_favorite=True,
        story_key=None,
        drop_reason=None,
    )


@pytest.mark.feature("render.shared-joins")
def test_a_trip_keeps_its_joins_where_a_screen_is_shared_by_photos_from_two_towns(
    tmp_path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap
):
    """The film is in the first town already and has no card that day, so the second photo would
    get one if it had a screen of its own. It once cost the film every effect."""
    town = Place(67.93, 13.09, "Moskenes", "Norway", "Europe/Oslo")
    next_town = Place(67.935, 13.095, "Reine", "Norway", "Europe/Oslo")
    night_before = _by_the_fjord("home-0703-duden-04", "2025-07-20T23:30", town)
    morning = (
        _by_the_fjord("home-0703-duden-07", "2025-07-21T05:05", town),
        _by_the_fjord("home-0703-duden-00", "2025-07-21T05:25", next_town),
    )
    more = (night_before, *morning)
    with slice_library(tmp_path / "library", fake_immich, marked=True, more=more) as server:
        film = make_film(
            tmp_path, server, *_TRIP, "--duration", "60", effects=_EVERYWHERE,
            env=outbound_trap.env(),
        )  # fmt: skip

    order = [row["asset_id"] for row in film.cut["carriers"]]
    assert order.index(morning[0].asset_id) == order.index(night_before.asset_id) + 1, order
    shared = [set(row.get("slot") or ()) for row in film.cut["carriers"]]
    assert {photo.asset_id for photo in morning} in shared, shared
    _assert_every_join_is_drawn(film)


@pytest.mark.feature("render.shared-joins")
def test_a_join_turns_on_the_beat_of_the_song_and_takes_no_time(
    tmp_path, library, outbound_trap: OutboundTrap
):
    song = tmp_path / "song.wav"
    beats = click_track(song, 100)
    asked = (*_YEAR, "--duration", "75")
    plain, joined = (
        make_film(
            tmp_path / name, library, *asked, effects=effects, music=song, env=outbound_trap.env()
        )
        for name, effects in (("plain", _NOWHERE), ("joined", _EVERYWHERE))
    )

    turns = [join.turns_at for join in _seen(joined, joined.plan.units) if join.effect in TURNS]
    on = [min(abs(turn - beat) for beat in beats) <= 0.08 for turn in turns]
    assert turns and sum(on) >= 0.7 * len(on), turns
    assert abs(plain.seconds - joined.seconds) < 0.05
    # The same places without the joins cut straight, so what the other tests see is the join's.
    cuts = _seen(plain, joined.plan.units)
    assert cuts and not any(join.drawn for join in cuts), cuts


@pytest.mark.feature("render.shared-joins")
def test_the_app_finds_a_join_by_itself_and_the_film_shows_it(
    tmp_path, library, outbound_trap: OutboundTrap
):
    film = make_film(
        tmp_path, library, *_YEAR, "--duration", "75", effects="", env=outbound_trap.env()
    )

    _assert_every_join_is_drawn(film)


@pytest.mark.feature("render.shared-joins")
def test_a_face_over_half_the_photo_gets_no_shape_and_the_film_its_cuts(
    tmp_path, library, outbound_trap: OutboundTrap
):
    asked = (*_YEAR, "--duration", "75")
    env = outbound_trap.env()
    planned = make_film(tmp_path / "planned", library, *asked, effects=_CLOSE_UPS, env=env)
    assert not {unit.effect for unit in planned.plan.units} & {COLOUR, INSET}
    assert "could not be prepared" not in planned.result.output

    old = _CLOSE_UPS + _PLANNED_ALL_THE_SAME
    film = make_film(tmp_path / "old", library, *asked, effects=old, env=env)
    on_faces = [unit for unit in film.plan.units if unit.effect in {COLOUR, INSET}]
    assert on_faces
    assert film.result.output.count("could not be prepared") == len(on_faces)
    seen = _seen(film, on_faces)
    assert seen and not any(join.drawn for join in seen), seen


@pytest.mark.feature("render.shared-joins")
def test_effects_off_leaves_the_film_without_any(tmp_path, library, outbound_trap: OutboundTrap):
    from immich_memories.analysis.dynamic.saved import DYNAMIC_PLAN_FILE
    from immich_memories.processing.render_inputs import RENDER_INPUTS_FILE
    from tests.integration.features.real_editor import home_on, run
    from tests.integration.features.scripted_preparation import _SCRIPTED_PREPARATION

    off = {"IMMICH_MEMORIES_EFFECTS__ENABLED": "false"}
    home = home_on(tmp_path / "home", library, outbound_trap.env() | off)
    result = run(
        home, "generate", *_YEAR, "--duration", "30", "--no-music", "--quiet", "--no-render",
        child=_EVERYWHERE + _SCRIPTED_PREPARATION,
    )  # fmt: skip

    assert result.returncode == 0, result.explain()
    assert not list((tmp_path / "home").rglob(DYNAMIC_PLAN_FILE))
    # Its shots join as they did before there were effects: read from the shots, not cut.
    [cut] = (tmp_path / "home").rglob(RENDER_INPUTS_FILE)
    assert json.loads(cut.read_text())["binding"]["policy"]["transition"] == "smart"
