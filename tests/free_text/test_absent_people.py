"""A request for no people keeps no picture a face or a caption puts someone in (#2327).

Every caption here is invented. A face nobody has read yet is unknown, never zero: a "no
people" request reads it from Immich on the spot, and says in its trace what it could not see.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

import pytest

from immich_memories.api.models import AssetFace, Person
from immich_memories.free_text.face_reads import ImmichFaceReader
from immich_memories.free_text.facts import LibraryFacts
from immich_memories.free_text.lexicon import Lexicon
from immich_memories.free_text.library import LibraryPicture, LibraryView
from immich_memories.free_text.linking import Household, WhenLink, WhereLink, WhoLink
from immich_memories.free_text.pool import Translation, build_pool
from immich_memories.free_text.reading import Reading
from immich_memories.free_text.subject import Subject
from immich_memories.store.editorial_preparation import faces_unread
from tests.annotation_rows import annotation_store
from tests.free_text.banked import BankedAsker
from tests.immich_fakes import fake_immich_client

NOBODY = Household({})


def _picture(asset_id: str, caption: str, face_count: int | None = None) -> LibraryPicture:
    at = datetime(2023, 8, 1, 12, tzinfo=UTC)
    return LibraryPicture(asset_id, at, "photo", caption=caption, face_count=face_count)


def _no_people(lexicon: Lexicon, *pictures: LibraryPicture, faces: Any = None):
    view = LibraryView(pictures=pictures, people={}, sharpness_line=None)
    asked = Translation(
        reading=Reading(request="just the view, nobody in it"),
        who=WhoLink(absent_company="people"),
        when=WhenLink(),
        where=WhereLink(),
        facts=LibraryFacts(),
        subject=Subject(heads=(), words=(), main=()),
    )
    # WHY: stands in for the model server, asked what the request leaves out; nothing beyond
    # the people `absent_company` already carries.
    asker = BankedAsker(*[{"reason": "banked", "choices": []}] * 3)
    return build_pool(asked, view, NOBODY, lexicon, asker, faces=faces)


class _Faces:
    # WHY: stands in for Immich's face detection, read through its faces endpoint.
    def __init__(self, counts: Mapping[str, int]) -> None:
        self.counts = counts
        self.asked: list[str] = []

    def face_counts(self, asset_ids: Sequence[str]) -> Mapping[str, int]:
        self.asked += asset_ids
        return {a: self.counts[a] for a in asset_ids if a in self.counts}


def _ids(pool: Any) -> set[str]:
    return {picture.asset_id for picture in pool.pictures}


def _step(pool: Any) -> str:
    return next(s for s in pool.funnel if s.name == "absent company").reason.rule


def test_a_face_never_read_is_read_now_and_an_anonymous_one_drops_the_picture(
    lexicon: Lexicon,
) -> None:
    faces = _Faces({"stranger": 1, "empty": 0})
    pool = _no_people(
        lexicon,
        _picture("stranger", "A pier over calm water"),
        _picture("empty", "A pier over calm water"),
        _picture("known-empty", "A pier over calm water", face_count=0),
        _picture("named", "A woman on a pier", face_count=1),
        faces=faces,
    )

    assert _ids(pool) == {"empty", "known-empty"}
    # Only what is still unknown after the captions spoke is read.
    assert faces.asked == ["stranger", "empty"]
    assert "faces read now for 2 pictures" in _step(pool)


def test_a_face_that_could_not_be_read_keeps_the_picture_and_says_so(lexicon: Lexicon) -> None:
    pool = _no_people(lexicon, _picture("unreadable", "A pier over calm water"), faces=_Faces({}))

    assert _ids(pool) == {"unreadable"}
    rule = _step(pool)
    assert "1 picture's faces could not be read" in rule
    assert "a person no face detector and no caption caught can still be in frame" in rule


def test_without_a_face_reader_the_unknown_faces_are_stated_not_assumed_empty(
    lexicon: Lexicon,
) -> None:
    pool = _no_people(lexicon, _picture("unread", "A pier over calm water"))

    assert _ids(pool) == {"unread"}
    assert "1 picture's faces could not be read" in _step(pool)


@pytest.mark.parametrize(
    "caption",
    [
        "A group of individuals standing on a pier",
        "Someone walking along the shore",
        "Runners on a forest trail",
        "A bride and groom under a stone arch",
        "Students sitting in a courtyard",
        "A dad pushing a stroller in a park",
        "Attendees listening in a conference hall",
        "A snowboarder on a steep slope",
    ],
)
def test_an_ordinary_word_for_people_drops_the_picture(caption: str, lexicon: Lexicon) -> None:
    pool = _no_people(lexicon, _picture("someone", caption, face_count=0))

    assert _ids(pool) == set()


@pytest.mark.parametrize(
    "caption",
    [
        "Green fields under a cloudy sky",
        "A village on a hillside at dusk",
        "A white church in a lush valley",
        "A mannequin in a shop window",
    ],
)
def test_words_wordnet_files_under_person_that_show_nobody_keep_the_picture(
    caption: str, lexicon: Lexicon
) -> None:
    # The false friends that made #2061 curate the list: WordNet's person chain reaches them.
    pool = _no_people(lexicon, _picture("scenery", caption, face_count=0))

    assert _ids(pool) == {"scenery"}


def _face(face_id: str, person: Person | None = None) -> AssetFace:
    return AssetFace(
        id=face_id,
        person=person,
        boundingBoxX1=10,
        boundingBoxY1=10,
        boundingBoxX2=40,
        boundingBoxY2=40,
        imageWidth=100,
        imageHeight=100,
    )


def test_the_immich_reader_counts_every_face_and_banks_it_once() -> None:
    store = annotation_store()
    client = fake_immich_client()
    answers = {"stranger": [_face("f1"), _face("f2")], "empty": []}

    def faces_of(asset_id: str) -> list[AssetFace]:
        if asset_id not in answers:
            raise TimeoutError("no answer")
        return answers[asset_id]

    client.get_asset_faces.side_effect = faces_of

    counts = ImmichFaceReader(client, store).face_counts(["stranger", "empty", "lost"])

    assert counts == {"stranger": 2, "empty": 0}
    # Banked as read, a zero included: the next request pays nothing for them.
    assert faces_unread(store, ["stranger", "empty", "lost"]) == ("lost",)
