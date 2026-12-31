"""Reading where the eyes are: once a photo, and never in the way of the film."""

from __future__ import annotations

import logging
from dataclasses import replace

import sqlalchemy as sa

from immich_memories.analysis.runtime.film_faces import FilmFaces
from immich_memories.db.tables import photo_eyes
from immich_memories.photos.face_eyes import SeenEyes
from tests.test_face_search import _photo

_FACE = (0.3, 0.2, 0.7, 0.6)
_SEEN = SeenEyes(
    left=(0.4, 0.4),
    right=(0.6, 0.41),
    settled=True,
    apart=80.5,
    dark=0.7,
    open=0.6,
    with_lights=(0.7, 0.6),
    turned=0.02,
    leans=1.0,
    light=0.55,
    burnt=0.0,
    tint=(8.0, 12.0),
)
_KIT = _photo(3, "photo")


class _Finder:
    def __init__(self, seen=_SEEN) -> None:
        self.seen, self.runs = seen, 0

    def eyes(self, _picture, _face):
        self.runs += 1
        if isinstance(self.seen, Exception):
            raise self.seen
        return self.seen


def _reader(store, finder, preview=None) -> FilmFaces:
    import cv2
    import numpy as np

    plain = cv2.imencode(".jpg", np.full((80, 60, 3), 90, np.uint8))[1].tobytes()
    faces = FilmFaces(store, lambda _id: preview or plain, lambda asset: asset)
    faces._finder = finder
    return faces


def test_a_film_that_asks_twice_says_once_that_it_has_no_detector(store, monkeypatch, caplog):
    # WHY: the detector comes with the app; here its file can't be opened.
    def broken():
        raise OSError("no such file")

    monkeypatch.setattr("immich_memories.photos.face_eyes.EyeFinder", broken)
    faces = _reader(store, None)

    # The run of faces asks, and so does the wall of a face.
    assert not faces.ready() and not faces.ready()
    assert caplog.text.count("No run of faces") == 1


def test_a_face_is_read_once_and_known_to_the_next_film(store):
    finder = _Finder()
    assert [_reader(store, finder).eyes(_KIT, _FACE) for _film in range(2)] == [_SEEN, _SEEN]
    assert finder.runs == 1


def test_a_face_without_eyes_is_known_as_that(store):
    finder = _Finder(None)
    assert [_reader(store, finder).eyes(_KIT, _FACE) for _film in range(2)] == [None, None]
    assert finder.runs == 1


def test_another_picture_or_another_reader_is_read_again(store):
    import cv2
    import numpy as np

    finder = _Finder()
    _reader(store, finder).eyes(_KIT, _FACE)
    edited = cv2.imencode(".jpg", np.full((80, 60, 3), 200, np.uint8))[1].tobytes()
    _reader(store, finder, edited).eyes(_KIT, _FACE)
    assert finder.runs == 2
    with store.begin() as connection:
        connection.execute(sa.update(photo_eyes).values(made_with="older"))
    finder.seen = replace(_SEEN, dark=0.5)
    assert _reader(store, finder, edited).eyes(_KIT, _FACE) == finder.seen


def test_a_photo_that_cant_be_read_is_one_less_and_not_saved(store):
    finder = _Finder(RuntimeError("out of memory"))
    assert _reader(store, finder).eyes(_KIT, _FACE) is None
    assert _reader(store, _Finder(), b"no picture").eyes(_KIT, _FACE) is None
    finder.seen = _SEEN
    assert _reader(store, finder).eyes(_KIT, _FACE) == _SEEN


def test_a_store_that_fails_costs_the_saving_and_one_line(store, caplog):
    with store.begin() as connection:
        photo_eyes.drop(connection)
    reader = _reader(store, _Finder())
    with caplog.at_level(logging.WARNING):
        assert [reader.eyes(_KIT, _FACE) for _photo_ in range(3)] == [_SEEN] * 3
    assert len(caplog.records) == 1
