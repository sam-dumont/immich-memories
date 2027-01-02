"""What a themed moment in a finished HDR film is measured by: the pictures of its group in their
colours, and the shots that left their place by date in theirs.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import ExitStack, contextmanager

import pytest

from immich_memories.analysis.dynamic.units import Unit
from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import OutboundTrap, film_facts
from tests.integration.features.film_slice import FilmSlice, make_film
from tests.integration.features.group_films import Film, _span
from tests.integration.features.hdr_effects import (
    _NOTHING,
    _WHOLE,
    KINDS,
    SAME,
    assert_shows_each_picture_as_it_is_on_its_own,
)
from tests.integration.features.hdr_films import (
    HDR_OUTPUT,
    HLG,
    assert_hdr,
    frames_of,
    hdr_library,
    plain_colours,
    share_of,
)
from tests.integration.features.theme_films import (
    _CAPTIONS,
    _DESCRIBED,
    _FADES,
    _MONTH,
    _library_says,
)

_THEMES = "themes"
# The same film, whose shots fade into each other.
_FADING = "themes, smart"


@contextmanager
def themed_films(
    tmp_path_factory: pytest.TempPathFactory,
    fake_immich: FakeImmichServer,
    outbound_trap: OutboundTrap,
) -> Iterator[Film]:
    """The month with its themed moments, and without any effect: there each photo is on its own."""
    made: dict[tuple[str, str, str], FilmSlice] = {}
    libraries = ExitStack()

    def of(effect: str, transfer: str, orientation: str = "portrait") -> FilmSlice:
        which = effect, transfer, orientation
        if which not in made:
            root = tmp_path_factory.mktemp(f"hdr-{effect or 'plain'}")
            server = libraries.enter_context(
                hdr_library(root, fake_immich, with_video=transfer == HLG)
            )
            made[which] = make_film(
                root, server, *_MONTH, "--orientation", orientation,
                *(() if effect else _WHOLE),
                *(_FADES if effect == _FADING else ()),
                effects=_DESCRIBED if effect else _NOTHING,
                env=_library_says(outbound_trap, _CAPTIONS, square=orientation == "square") | HDR_OUTPUT,
            )  # fmt: skip
        assert_hdr(made[which].film, transfer)
        return made[which]

    with libraries:
        yield of


def assert_a_themed_moment_shows_each_picture(film: Film, transfer: str, orientation: str) -> None:
    made = film(_THEMES, transfer, orientation)
    assert made.plan.passages, made.result.explain()

    assert_shows_each_picture_as_it_is_on_its_own(film, _THEMES, transfer, orientation)


def assert_the_shots_beside_its_group_keep_their_light(film: Film, transfer: str) -> None:
    kinds = KINDS[transfer]
    colours = plain_colours(film("", transfer), kinds)
    made = film(_THEMES, transfer)

    looked_at = 0
    for passage in made.plan.passages:
        starts, ends = _span(made, _group_of(made, passage.shots))
        # The shots of a moment play within a few seconds of its group.
        around = frames_of(made.film, max(0.0, starts - 12), ends - starts + 24, rate=4)
        for shot in set(passage.shots) & kinds.keys():
            if (colour := colours.get(kinds[shot])) is not None:
                looked_at += 1
                assert max(share_of(frame, colour, SAME) for frame in around) >= 0.3, shot
    assert looked_at


def assert_a_film_that_fades_shows_the_pictures_alike(film: Film, transfer: str) -> None:
    made = film(_FADING, transfer)
    assert made.plan.passages, made.result.explain()

    assert_shows_each_picture_as_it_is_on_its_own(film, _FADING, transfer)
    # The sound ends with the picture: nothing the fades take is counted twice.
    assert film_facts(made.film).duration == pytest.approx(made.seconds, abs=0.1)


def _group_of(made: FilmSlice, shots: tuple[str, ...]) -> Unit:
    """The group that stands with the shots of a themed moment."""
    return next(
        unit
        for unit in made.plan.units
        if unit.kind == "group" and {unit.anchor, *unit.chosen} & set(shots)
    )
