"""What the tests of a lively film's pace share: the films, and what it may not lose."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path

import pytest

from immich_memories.analysis.dynamic.rules import whole_need
from immich_memories.analysis.dynamic.units import Unit
from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import OutboundTrap, film_facts
from tests.integration.features.film_slice import FilmSlice, make_film, slice_library
from tests.integration.features.hdr_effects import (
    _NOTHING,
    _WHOLE,
    assert_shows_each_picture_as_it_is_on_its_own,
)
from tests.integration.features.hdr_films import (
    HDR_OUTPUT,
    HLG,
    HLG_KIND,
    assert_hdr,
    hdr_library,
)
from tests.integration.features.scripted_preparation import shots_that_look
from tests.integration.features.theme_films import _CAPTIONS, _DESCRIBED, _MONTH, _library_says

_YEAR = ("--memory-type", "year_in_review", "--year", "2025", "--include-photos")


def _groups(made: FilmSlice) -> list[Unit]:
    return [unit for unit in made.plan.units if unit.kind == "group"]


def _plays(made: FilmSlice) -> bool:
    """Compare every group with its drawing between beats five and eight of the layout."""
    for unit in _groups(made):
        # A closing wall fits its whole move into the last video's running time.
        assert unit.beats
        scale = unit.beats / whole_need(unit).comfortable if unit.repeated else 1.0
        if not made.drawn(unit) or not made.shows(unit, 5 * scale, 8 * scale):
            return False
    return True


def _keeps_its_groups(calm: FilmSlice, lively: FilmSlice) -> None:
    assert calm.plan.photo_seconds is None
    assert lively.plan.photo_seconds < 4.0
    assert _groups(calm), "the calm film has no group to lose"
    assert len(_groups(lively)) >= len(_groups(calm))


def assert_keeps_the_groups_of_a_calm_one(
    root: Path, fake_immich: FakeImmichServer, trap: OutboundTrap, orientation: str, seconds: int
) -> None:
    films = {}
    with slice_library(root, fake_immich) as server:
        for answer in ("calm", "lively"):
            films[answer] = make_film(
                root / answer, server, *_YEAR,
                "--duration", str(seconds), "--orientation", orientation,
                effects=shots_that_look(answer), env=trap.env(),
            )  # fmt: skip
    calm, lively = films["calm"], films["lively"]

    _keeps_its_groups(calm, lively)
    assert _plays(lively)
    # They cost the film no length: as long as the calm one, give or take a photo.
    assert film_facts(lively.film).duration == pytest.approx(
        film_facts(calm.film).duration, abs=5.0
    )


@contextmanager
def themed_films(
    tmp_path_factory: pytest.TempPathFactory, fake_immich: FakeImmichServer, trap: OutboundTrap
) -> Iterator[Callable[..., FilmSlice]]:
    """The month with its themed moments, calm or lively, and without any effect for `""`."""
    made: dict[tuple[str, str, str], FilmSlice] = {}
    libraries = ExitStack()

    def of(answer: str, transfer: str = "", orientation: str = "portrait") -> FilmSlice:
        which = answer, transfer, orientation
        if which not in made:
            root = tmp_path_factory.mktemp(f"pace-{answer or 'plain'}")
            server = libraries.enter_context(
                hdr_library(root, fake_immich, with_video=transfer == HLG)
                if transfer
                else slice_library(root, fake_immich)
            )
            made[which] = make_film(
                root, server, *_MONTH, "--orientation", orientation,
                *(() if answer else _WHOLE),
                effects=_DESCRIBED + shots_that_look(answer) if answer else _NOTHING,
                env=_library_says(trap, _CAPTIONS) | (HDR_OUTPUT if transfer else {}),
            )  # fmt: skip
        if transfer:
            assert_hdr(made[which].film, transfer)
        return made[which]

    with libraries:
        yield of


def assert_a_lively_hdr_film_keeps_the_groups_of_a_calm_one(
    themed_film: Callable[..., FilmSlice], transfer: str
) -> None:
    _keeps_its_groups(themed_film("calm", transfer), themed_film("lively", transfer))


def assert_groups_of_a_lively_hdr_film_keep_their_colours(
    themed_film: Callable[..., FilmSlice], transfer: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A picture of the lively film's mosaic, and of no shot: in HLG none of them had a gain map.
    monkeypatch.setitem(HLG_KIND, "trip-0712-cargo-bike", (2, True))
    assert_shows_each_picture_as_it_is_on_its_own(themed_film, "lively", transfer)
