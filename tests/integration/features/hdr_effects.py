"""What the tests of the effects in HDR share: their films, and what a group has to look like.

What a picture has to look like is what the same film shows of it without the effect. `hdr_films`
says how it is measured.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import ExitStack, contextmanager

import numpy as np
import pytest

from immich_memories.analysis.dynamic.group_places import SPARE
from immich_memories.analysis.dynamic.units import Unit
from immich_memories.processing.group_grids import CAROUSEL, LARGE, MOSAIC
from immich_memories.processing.group_grids import KINDS as KINDS_OF_GROUP
from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.film_slice import FilmSlice, make_film
from tests.integration.features.group_films import (
    _IN_TURN,
    _OVER_THE_SCREEN,
    Film,
    _film_with,
    _group_level,
    _groups,
    _only,
    _span,
)
from tests.integration.features.hdr_films import (
    HDR_OUTPUT,
    HLG,
    HLG_KIND,
    KIND,
    PQ,
    STANDARD,
    Colour,
    assert_hdr,
    assert_standard,
    frame_at,
    ground_and_shadow,
    hdr_library,
    live_clip,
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

# Every place of a wall as one that shows somebody's head from near, whoever is on the photo.
_NEAR = """
from immich_memories.processing import group_layouts as _group_layouts
from immich_memories.processing.group_wall import HEADS as _HEADS

_whole_wall = _group_layouts._LAYOUTS["wall"]


def _near_wall(canvas, pictures, moments, look, *args, **cells):
    heads = {row.key: (0.4, 0.3, 0.6, 0.5) for row in pictures}
    return _whole_wall(canvas, pictures, moments, look | {_HEADS: heads}, *args, **cells)


_group_layouts._LAYOUTS["wall"] = _near_wall
"""

# The film without any effect shows its photos as films without effects do. The look that comes with
# effects puts light bands of a photo's own colours beside it, which would count as another picture.
_WHOLE = ("--scale-mode", "blur")

JOINS = "joins"
FADES = "fades"
# With effects on, a film ends out of focus instead.
_TO_WHITE = {"IMMICH_MEMORIES_TITLE_SCREENS__FADE_COLOR": "white"}
_IN_STANDARD = {"IMMICH_MEMORIES_OUTPUT__HDR_MODE": "sdr"}
KINDS = {PQ: KIND, HLG: HLG_KIND}
# These layouts can fill every place from photos without a gain map.
_EXTRA_GAIN_MAPS = {
    "portrait": _OVER_THE_SCREEN | {LARGE},
    "landscape": _OVER_THE_SCREEN | {LARGE, CAROUSEL},
    "square": {LARGE, MOSAIC, CAROUSEL},
}
# How far a soft background may be from its lightness in a standard film, of 100. How much of the
# light the shadows on it leave in a standard film, and how far from that an HDR film may be.
AS_LIGHT = 5
_SHADOW = 0.64
_AS_DARK = 0.1


@contextmanager
def films_in_hdr(
    tmp_path_factory: pytest.TempPathFactory, fake: FakeImmichServer, trap: OutboundTrap
) -> Iterator[Film]:
    """One film per effect, format and orientation, "" being the film without any effect. With
    `plays` all its photos are Live Photos that play, and `near` makes its wall one of heads.
    `STANDARD` is the one to compare with."""
    made: dict[tuple[str, str, str, bool, bool], FilmSlice] = {}
    libraries = ExitStack()

    def of(
        effect: str,
        transfer: str,
        orientation: str = "portrait",
        *,
        plays: bool = False,
        near: bool = False,
    ) -> FilmSlice:
        which = effect, transfer, orientation, plays, near
        if which not in made:
            root = tmp_path_factory.mktemp(f"hdr-{effect or 'plain'}")
            clip = root / "live.mp4" if plays else None
            if clip:
                live_clip(clip, transfer)
            server = libraries.enter_context(
                hdr_library(
                    root, fake, with_video=transfer == HLG, flat_video=effect == FADES, clip=clip
                )
            )
            only = _only(effect, orientation) if effect in KINDS_OF_GROUP else _EVERYWHERE
            made[which] = make_film(
                root, server, *_film_with(effect), "--orientation", orientation,
                *(_WHOLE if effect in ("", FADES) else ()),
                *(("--transition", "crossfade") if effect == FADES else ()),
                effects=_NOTHING if effect in ("", FADES) else only + (_NEAR if near else ""),
                env=trap.env() | HDR_OUTPUT | _group_level(effect, orientation)
                | (_TO_WHITE if effect == FADES else {})
                | (_IN_STANDARD if transfer == STANDARD else {}),
            )  # fmt: skip
        if transfer == STANDARD:
            assert_standard(made[which].film)
        else:
            assert_hdr(made[which].film, transfer)
        if effect in KINDS_OF_GROUP:
            assert {unit.effect for unit in _groups(made[which])} == {effect}
        return made[which]

    with libraries:
        yield of


def alternate_gain_maps_on_extras(plain: FilmSlice, monkeypatch: pytest.MonkeyPatch) -> None:
    # Keep the cut's balance of HLG videos and gain maps. The square carousel picks
    # every card from the plain half of the alternating stills, so include blue extras
    # too. Blue is the gain-map colour the film without effects shows.
    selected = {row["asset_id"] for row in plain.cut["carriers"]}
    blue = 2
    for key, (colour, gain_map) in KIND.items():
        if key not in selected and (gain_map or colour == blue):
            monkeypatch.setitem(HLG_KIND, key, (blue, True))


def assert_shows_each_picture_as_it_is_on_its_own(
    film: Film,
    effect: str,
    transfer: str,
    orientation: str = "portrait",
    **asked: bool,
) -> None:
    plain = film("", transfer, orientation)
    colours = plain_colours(plain, KINDS[transfer])
    with pytest.MonkeyPatch.context() as monkeypatch:
        if transfer == HLG and effect in _EXTRA_GAIN_MAPS[orientation]:
            alternate_gain_maps_on_extras(plain, monkeypatch)
        made = film(effect, transfer, orientation, **asked)
        _assert_group_colours(made, colours, transfer)


def _assert_group_colours(
    made: FilmSlice, colours: dict[tuple[int, bool], Colour], transfer: str
) -> None:
    for unit in _groups(made):
        frames = [frame_at(made.film, second) for second in _seconds(made, unit)]
        kinds, spare = (
            {
                KINDS[transfer][row.asset_id]
                for row in unit.pictures
                if bool(row.options.get(SPARE)) is apart
            }
            & colours.keys()
            for apart in (False, True)
        )
        shares = {
            kind: max(share_of(frame, colours[kind], SAME) for frame in frames)
            for kind in kinds | spare
        }
        seen = {kind for kind, share in shares.items() if share >= _SEEN}
        assert {gain_map for _colour, gain_map in kinds & seen} == {True, False}, kinds
        # A picture whose faces fit in no place may be missing, with a spare one in its place: one
        # in its own light too, and that nothing else in the group looks like.
        assert len(kinds - seen) <= len((spare - kinds) & seen), (colours, shares)


def assert_the_ground_is_as_light_as_in_a_standard_film(film: Film, transfer: str) -> None:
    colours = plain_colours(film("", transfer), KINDS[transfer])
    made = film(MOSAIC, transfer)

    for unit in _groups(made):
        starts, ends = _span(made, unit)
        last = max(row.enters or 0.0 for row in unit.pictures)
        still_open = starts + (last - 1.0) * (ends - starts) / unit.beats
        ground, shadow = ground_and_shadow(made.film, still_open, _settled(made, unit), transfer)
        meant = soft_ground(colours[KINDS[transfer][unit.pictures[0].asset_id]], transfer)
        print("ground and shadow", transfer, unit.pictures[0].asset_id, ground, meant, shadow)
        assert abs(ground - meant) <= AS_LIGHT, (ground, meant)
        assert abs(shadow - _SHADOW) <= _AS_DARK


def _settled(made: FilmSlice, unit: Unit) -> float:
    """A moment when every picture of a group stands in its place."""
    starts, ends = _span(made, unit)
    beat = (ends - starts) / unit.beats
    settled = starts + (max(row.enters or 0.0 for row in unit.pictures) + 1.0) * beat
    leaves = ends if unit.leaves is None else starts + unit.leaves * beat
    return (settled + leaves) / 2


def _seconds(made: FilmSlice, unit: Unit) -> list[float]:
    """When to look at a group: once if its pictures stand together, or each half beat, from the
    first card on, which is there for less than a second."""
    if unit.effect not in _IN_TURN:
        return [_settled(made, unit)]
    starts, ends = _span(made, unit)
    return list(np.arange(starts + 0.3, ends - 1.0, (ends - starts) / unit.beats / 2))
