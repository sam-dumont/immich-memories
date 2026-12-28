"""Reading where people stand, with no model, with a broken one, and never twice."""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import datetime

import cv2
import numpy as np
import pytest

from immich_memories.analysis.runtime import film_bodies
from immich_memories.analysis.runtime.film_bodies import FilmBodies
from immich_memories.analysis.structure.person_runs import Candidate
from immich_memories.db.tables import person_bodies
from immich_memories.operations.cut_progress import announcing_stages
from immich_memories.photos import body_model
from immich_memories.photos.body_model import BodyModel

_PHOTO = Candidate("photo", datetime(2025, 1, 1), 0.75, (0.45, 0.2, 0.55, 0.3))


class _Session:
    """One person, standing under the face asked about."""

    def __init__(self) -> None:
        self.runs = 0

    def run(self, _names, feed):
        assert feed["pixel_values"].shape == (1, 3, 312, 312)
        self.runs += 1
        scores = np.zeros((1, 100), np.float32)
        boxes = np.zeros((1, 100, 4), np.float32)
        masks = np.full((1, 100, 78, 78), -5, np.float32)
        scores[0, 0], boxes[0, 0] = 0.9, (0.5, 0.5, 0.25, 0.7)
        masks[0, 0, 12:66, 29:49] = 5
        return scores, boxes, masks


def _jpeg() -> bytes:
    return cv2.imencode(".jpg", np.full((800, 600, 3), 90, np.uint8))[1].tobytes()


def _reader(tmp_path, store, preview=None) -> FilmBodies:
    path = tmp_path / "model.onnx"
    return FilmBodies(path, store, lambda _id: preview or _jpeg(), lambda asset: asset)


def _with_model(monkeypatch) -> _Session:
    session = _Session()
    # WHY: the model is 38 MB and isn't on a test machine; what it answers is scripted.
    monkeypatch.setattr(BodyModel, "open", classmethod(lambda cls, _path: cls(session, "key")))
    return session


def test_a_photo_is_read_once_and_known_to_the_next_film(tmp_path, store, monkeypatch):
    session = _with_model(monkeypatch)
    answers = []
    for _film in range(2):
        reader = _reader(tmp_path, store)
        assert reader.ready()
        answers.append(reader.bodies([_PHOTO]))
    assert session.runs == 1
    assert answers[0] == answers[1] and answers[0]["photo"].height > 0.6


def test_a_slow_machine_says_how_many_are_done(tmp_path, store, monkeypatch):
    _with_model(monkeypatch)
    minutes = iter(range(0, 6000, 60))
    # WHY: a photo takes a slow machine seconds; the clock stands in for it.
    monkeypatch.setattr(film_bodies.time, "monotonic", lambda: next(minutes))
    reader = _reader(tmp_path, store)
    assert reader.ready()
    stages = []
    with announcing_stages(stages.append):
        reader.bodies([replace(_PHOTO, asset_id=f"photo-{n}") for n in range(3)])
    assert [(row.done, row.total) for row in stages] == [(0, 3), (1, 3), (2, 3), (3, 3)]


def test_a_store_that_can_t_be_written_costs_a_line_and_no_body(
    tmp_path, store, monkeypatch, caplog
):
    _with_model(monkeypatch)
    with store.begin() as connection:
        person_bodies.drop(connection)
    reader = _reader(tmp_path, store)
    assert reader.ready()
    with caplog.at_level(logging.INFO):
        assert set(reader.bodies([_PHOTO])) == {"photo"}
    assert [r.levelname for r in caplog.records] == ["WARNING"]


def test_a_photo_that_can_t_be_read_costs_only_itself(tmp_path, store, monkeypatch, caplog):
    _with_model(monkeypatch)
    reader = _reader(tmp_path, store, preview=b"no picture")
    assert reader.ready()
    with caplog.at_level(logging.INFO):
        assert reader.bodies([_PHOTO]) == {}
    assert len(caplog.records) == 1


@pytest.mark.parametrize(("content", "level"), [(None, "INFO"), (b"another file", "WARNING")])
def test_no_model_or_another_file_is_one_line_and_no_error(tmp_path, store, caplog, content, level):
    if content is not None:
        (tmp_path / "model.onnx").write_bytes(content)
    with caplog.at_level(logging.INFO, logger=film_bodies.__name__):
        assert not _reader(tmp_path, store).ready()
    assert [r.levelname for r in caplog.records] == [level]
    assert not body_model._OPENED
