"""Photos that fill the screen, from the library to the finished film.

An upright photo in a landscape film shows its marked subject three times as large once it is
cropped to the screen, whatever its move does. The library's stills are large enough to crop.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.film_slice import (
    COLOURS,
    FilmSlice,
    make_film,
    marks_shown,
    slice_library,
)
from tests.integration.features.real_editor import SERVED

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")

_FILM = ("--memory-type", "year_in_review", "--year", "2025", "--include-photos")
_ASKED = (*_FILM, "--duration", "60", "--orientation", "landscape")
_PLAIN = """
from immich_memories.analysis.dynamic import step

step._MAKERS = ()
"""
# Whole, a still's mark takes 8 % of a landscape screen at the closest frame of any move. Cropped to
# fill it, an upright one's takes 15 % before it moves at all.
_FILLED = 0.12


@pytest.fixture(scope="module")
def library(
    tmp_path_factory: pytest.TempPathFactory, fake_immich: FakeImmichServer
) -> Iterator[FakeImmichServer]:
    root = tmp_path_factory.mktemp("large")
    with slice_library(root, fake_immich, mark_subject=True, times=3) as server:
        yield server


def _upright_marks(film: FilmSlice, path: Path) -> list[float]:
    """How large each upright still of the cut is shown, those that are seen alone."""
    upright = [
        picture.asset_id
        for picture in SERVED.values()
        if picture.asset_id in COLOURS
        and picture.height > picture.width
        and picture.asset_id in str(film.cut)
    ]
    shown = marks_shown(path, upright)
    # A landscape still may share the colour and is never as large; a few frames of a fade may be.
    return [float(np.percentile(marks, 90)) for marks in shown if marks]


@pytest.mark.feature("render.photo-framing")
def test_photos_fill_the_screen_in_the_film_and_when_it_is_made_again(
    tmp_path, library, outbound_trap: OutboundTrap
):
    film = make_film(tmp_path, library, *_ASKED, effects=_PLAIN, env=outbound_trap.env())

    for made in (film, film.again()):
        marks = _upright_marks(made, made.film)
        assert marks and max(marks) > _FILLED, marks


@pytest.mark.feature("render.photo-framing")
@pytest.mark.parametrize(
    ("asked", "written", "effects"),
    [
        ((), {"IMMICH_MEMORIES_DEFAULTS__SCALE_MODE": "blur"}, _PLAIN),
        # With every effect the app ships around those photos.
        (("--scale-mode", "fit"), {}, ""),
    ],
    ids=["blur in the settings", "fit for this film, with its joins"],
)
def test_a_chosen_look_keeps_every_photo_whole_with_effects_on(
    tmp_path, library, outbound_trap: OutboundTrap, asked, written, effects
):
    film = make_film(
        tmp_path, library, *_ASKED, *asked, effects=effects, env=outbound_trap.env() | written
    )

    assert effects or film.plan.units, "no effect to hold this against"
    marks = _upright_marks(film, film.film)
    assert marks and max(marks) < _FILLED, marks

    other = replace(film, sound=(*film.sound, "--scale-mode", "faces")).again()
    filled = _upright_marks(other, other.film)
    assert filled and max(filled) > _FILLED, filled
