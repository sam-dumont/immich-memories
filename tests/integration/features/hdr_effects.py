"""What the tests of the effects in HDR share: their films, and what a group has to look like.

What a picture has to look like is what the same film shows of it without the effect. `hdr_films`
says how it is measured.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager

import pytest

from immich_memories.analysis.dynamic.many_pictures import SPARE
from immich_memories.analysis.dynamic.units import Unit
from immich_memories.processing.group_grids import MOSAIC
from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.film_slice import FilmSlice, make_film
from tests.integration.features.group_films import _FILM, _groups, _only, _span
from tests.integration.features.hdr_films import (
    HDR_OUTPUT,
    HLG,
    HLG_KIND,
    KIND,
    PQ,
    assert_hdr,
    frame_at,
    ground_and_shadow,
    hdr_library,
    plain_colours,
    share_of,
    soft_ground,
)
from tests.integration.features.join_films import _EVERYWHERE

# How far a picture may be from its own colour, of 1024 codes, and how much of the frame each
# colour of a group covers at least.
SAME = 8
_SEEN = 0.01
_NOTHING = """
from immich_memories.analysis.dynamic import step

step._MAKERS = ()
"""

JOINS = "joins"
KINDS = {PQ: KIND, HLG: HLG_KIND}
# WHY: known fault. Groups and joins darken and lighten an HDR film's values as if they were those
# of ordinary video, so it comes out too dark; it turns red once mended.
AS_VIDEO = pytest.mark.xfail(strict=True, raises=AssertionError, reason="#3458")
# How far a soft background may be from its lightness in a standard film, of 100, and how much of
# the light the deepest shadow on it leaves there at least.
AS_LIGHT = 5
_SHADOW = 0.5

Film = Callable[[str, str], FilmSlice]


@contextmanager
def films_in_hdr(
    tmp_path_factory: pytest.TempPathFactory, fake: FakeImmichServer, trap: OutboundTrap
) -> Iterator[Film]:
    """One film per effect and HDR format, "" being the film without any."""
    made: dict[tuple[str, str], FilmSlice] = {}
    libraries = ExitStack()

    def of(effect: str, transfer: str) -> FilmSlice:
        if (effect, transfer) not in made:
            root = tmp_path_factory.mktemp(f"hdr-{effect or 'plain'}")
            server = libraries.enter_context(hdr_library(root, fake, with_video=transfer == HLG))
            made[effect, transfer] = make_film(
                root, server, *_FILM, "--orientation", "portrait",
                effects=_NOTHING if not effect else _EVERYWHERE if effect == JOINS else _only(effect),
                env=trap.env() | HDR_OUTPUT,
            )  # fmt: skip
        assert_hdr(made[effect, transfer].film, transfer)
        return made[effect, transfer]

    with libraries:
        yield of


def assert_shows_each_picture_as_it_is_on_its_own(film: Film, effect: str, transfer: str) -> None:
    colours = plain_colours(film("", transfer), KINDS[transfer])
    made = film(effect, transfer)

    for unit in _groups(made):
        frame = frame_at(made.film, _settled(made, unit))
        # A spare picture only shows in the place of a lost one.
        shown = [row.asset_id for row in unit.pictures if not row.options.get(SPARE)]
        kinds = {KINDS[transfer][asset_id] for asset_id in shown} & colours.keys()
        shares = {kind: share_of(frame, colours[kind], SAME) for kind in kinds}
        assert {gain_map for _colour, gain_map in kinds} == {True, False}, kinds
        assert min(shares.values()) >= _SEEN, (colours, shares)


def assert_the_ground_is_as_light_as_in_a_standard_film(film: Film, transfer: str) -> None:
    colours = plain_colours(film("", transfer), KINDS[transfer])
    made = film(MOSAIC, transfer)

    for unit in _groups(made):
        frame = frame_at(made.film, _settled(made, unit))
        ground, shadow = ground_and_shadow(frame, transfer, colours.values())
        meant = soft_ground(colours[KINDS[transfer][unit.pictures[0].asset_id]], transfer)
        print("ground and shadow", transfer, unit.pictures[0].asset_id, ground, meant, shadow)
        assert abs(ground - meant) <= AS_LIGHT, (ground, meant)
        assert shadow >= _SHADOW


def _settled(made: FilmSlice, unit: Unit) -> float:
    """A moment when every picture of a group stands in its place."""
    starts, ends = _span(made, unit)
    beat = (ends - starts) / unit.beats
    settled = starts + (max(row.enters or 0.0 for row in unit.pictures) + 1.0) * beat
    leaves = ends if unit.leaves is None else starts + unit.leaves * beat
    return (settled + leaves) / 2
