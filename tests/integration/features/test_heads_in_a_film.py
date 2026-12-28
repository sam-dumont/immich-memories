"""The heads a film looks for, and that the same film made again looks for none.

The film is a whole `generate` with the effects this version ships. Only the encoder is a stand-in:
it writes down which squares it was given, so a photo that is read twice shows.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.film_slice import FilmSlice, make_film, slice_library

pytestmark = [
    pytest.mark.fake_immich_only("films a fake Immich of its own"),
    pytest.mark.feature("render.photo-framing"),
]

_FILM = ("--memory-type", "year_in_review", "--year", "2025", "--include-photos")
_ASKED = (*_FILM, "--duration", "60", "--orientation", "portrait")
# WHY: the real encoder is an 88 MB download. This one describes a patch by its mean colour.
_ENCODER = """
import hashlib as _hashlib
import os as _os

import numpy as _np

from immich_memories import generate_heads as _generate_heads
from immich_memories.triage import encoder as _encoder


class _Session:
    def get_inputs(self):
        return [type("Input", (), {"name": "pixels"})()]

    def run(self, _names, feed):
        batch = feed["pixels"]
        with open(_os.environ["FEATURE_SQUARES"], "a") as told:
            told.writelines(_hashlib.sha256(row.tobytes()).hexdigest() + "\\n" for row in batch)
        tokens = _np.zeros((len(batch), 257, 384), _np.float32)
        patches = batch.reshape(len(batch), 3, 16, 14, 16, 14).mean(axis=(3, 5))
        tokens[:, 1:, :3] = patches.reshape(len(batch), 3, 256).transpose(0, 2, 1)
        tokens[:, 1:, 3] = 1
        return [tokens]


class _Colours(_encoder.DinoEncoder):
    @classmethod
    def open(cls, *_args, **_kwargs):
        return _encoder.DinoEncoder(_Session(), "colours")


def _finder(params):
    from immich_memories.photos.found_heads import HeadFinder

    return HeadFinder(
        _Colours.open(),
        lambda: _generate_heads._examples(params),
        _generate_heads._saved(params),
    )


_generate_heads._finder = _finder
"""
_FULL_DISK = """
from sqlalchemy.exc import OperationalError as _OperationalError

from immich_memories.store import photo_heads as _photo_heads


def _refuse(*_args, **_kwargs):
    raise _OperationalError("insert", {}, OSError("no space left"))


_photo_heads.bank_rows = _refuse
"""


_BROKEN_MODEL = """
def _broken(*_args, **_kwargs):
    raise RuntimeError("the model can't be read")


_Colours.open = _broken
"""


@pytest.fixture(scope="module")
def library(
    tmp_path_factory: pytest.TempPathFactory, fake_immich: FakeImmichServer
) -> Iterator[FakeImmichServer]:
    with slice_library(tmp_path_factory.mktemp("heads"), fake_immich) as server:
        yield server


def _made(root: Path, library: FakeImmichServer, trap: OutboundTrap, effects: str) -> FilmSlice:
    told = {"FEATURE_SQUARES": str(root / "squares.txt")}
    return make_film(root, library, *_ASKED, effects=effects, env=trap.env() | told)


def _squares(root: Path) -> list[str]:
    return (root / "squares.txt").read_text().split()


def test_a_photo_is_searched_once_whether_its_film_is_made_once_or_twice(
    tmp_path, library, outbound_trap: OutboundTrap
):
    film = _made(tmp_path, library, outbound_trap, _ENCODER)
    first = _squares(tmp_path)

    again = film.again()

    assert first and len(first) == len(set(first)), "a photo was searched twice"
    assert _squares(tmp_path) == first, "the second render searched again"
    assert again.seconds == pytest.approx(film.seconds, abs=0.1)


def test_a_store_that_cannot_be_written_costs_the_film_nothing(
    tmp_path, library, outbound_trap: OutboundTrap
):
    film = _made(tmp_path, library, outbound_trap, _ENCODER + _FULL_DISK)

    assert _squares(tmp_path) and film.seconds > 20


def test_a_film_without_the_picture_model_says_so_and_is_made(
    tmp_path, library, outbound_trap: OutboundTrap
):
    film = _made(tmp_path, library, outbound_trap, "")

    assert "the picture model isn't installed" in film.result.output
    assert film.seconds > 20


def test_a_model_that_fails_on_every_photo_is_told_once(
    tmp_path, library, outbound_trap: OutboundTrap
):
    film = _made(tmp_path, library, outbound_trap, _ENCODER + _BROKEN_MODEL)

    assert film.result.output.count("can't be looked for") == 1
    assert film.seconds > 20
