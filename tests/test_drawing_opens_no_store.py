"""Opening a store also upgrades it, so nothing that draws a film may do that to look something up:
it uses the store its run has open, and does without where there is none."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

import immich_memories
from immich_memories.db import close_stores, open_store, opened_store, resolve_location
from immich_memories.generate_captions import _at_their_events
from immich_memories.generate_extra_pictures import picture_files
from immich_memories.generate_heads import FilmHeads
from tests.test_found_heads import Library, _film

_SOURCE = Path(immich_memories.__file__).parent
_DRAWS = [
    *(
        path
        for path in _SOURCE.glob("generate_*.py")
        # They keep the run's own record, and a saved cut is read from the store.
        if path.name not in {"generate_progress.py", "generate_saved_cut.py"}
    ),
    *(
        path
        for folder in ("photos", "processing", "titles")
        for path in _SOURCE.glob(f"{folder}/**/*.py")
    ),
]


@pytest.fixture
def film(tmp_path, monkeypatch):
    params = _film(tmp_path, monkeypatch, Library(), encoder=True)
    close_stores()
    path = resolve_location(params.config).sqlite_path
    path.unlink(missing_ok=True)
    return params, path


def test_heads_are_found_without_a_store_and_none_is_made(film):
    params, store = film
    photo = params.clips[-1].asset

    assert len(FilmHeads().on(photo, params).faces) == 2
    assert not store.exists()


def test_extra_pictures_that_cant_be_checked_stay_out_and_no_store_is_made(film, tmp_path):
    params, store = film

    assert picture_files(params, ["photo-1"], tmp_path / "out") == {}
    assert not store.exists()


def test_captions_keep_their_towns_and_no_store_is_made(film):
    params, store = film

    assert _at_their_events(params.config, [], "") == []
    assert not store.exists()


def test_the_store_a_run_has_open_is_the_one_used(film):
    params, store = film
    assert opened_store(params.config) is None
    opened = open_store(params.config)

    FilmHeads().on(params.clips[-1].asset, params)

    assert opened_store(params.config) is opened and store.exists()


def test_no_module_that_draws_can_open_one():
    named = {
        path.relative_to(_SOURCE).as_posix()
        for path in _DRAWS
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if getattr(node, "id", None) == "open_store" or getattr(node, "attr", None) == "open_store"
    }
    assert named == set()
