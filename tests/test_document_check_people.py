"""Somebody photographed at the scene is no document, whatever is printed around them.

The document head has only seen figures cut out of documents: a sign above a child, a number on
a shirt or a bright play room reads as a logo or a screenshot. The frame head, trained on
photographs, overrules it when it is sure that it sees people.
"""

from __future__ import annotations

import pytest

from immich_memories.analysis.audience.shareability import load_detector_heads
from immich_memories.store.asset_annotations import AssetAnnotationFactRepository
from tests.annotation_rows import add_rows, annotation_store

HEADS = {"doc_docling": "det-v2", "frame_kind": "public-v1"}
SURE = ("people_moment", 0.91)


def _document(label: str, frame: tuple[str, float], size=(3024, 4032), versions=HEADS) -> set[str]:
    """What both reads of the bank make of the document head's answer."""
    store = annotation_store()
    if size is not None:
        add_rows(store, "annotation_assets", {"asset_id": "a", "width": size[0], "height": size[1]})
    add_rows(
        store,
        "head_facts",
        *(
            {"asset_id": "a", "head": head, "version": versions[head]}
            | {"label": answer, "confidence": confidence}
            for head, (answer, confidence) in (("doc_docling", (label, 0.6)), ("frame_kind", frame))
        ),
    )
    facts = AssetAnnotationFactRepository(
        store, description_model=None, head_versions=versions, pixel_producer_key="pixel-v1"
    ).facts_for(("a",))
    return {
        dict(facts.as_mapping()["a"].heads)["doc_docling"],
        load_detector_heads(store, ["a"], versions)["a"]["doc_docling"],
    }


@pytest.mark.parametrize("label", ["logo", "screenshot_from_computer", "table", "qr_code"])
def test_people_at_the_scene_are_a_photograph(label):
    assert _document(label, SURE) == {"photograph"}


@pytest.mark.parametrize(
    "frame",
    [
        pytest.param(("people_moment", 0.65), id="a-poster-with-a-face"),
        pytest.param(("meaningful_record", 1.0), id="an-identity-card"),
        pytest.param(("screen_or_document", 0.999), id="an-invitation-with-a-photo"),
        pytest.param(("place_or_scenery", 0.9999), id="a-place-is-only-asked-about-maps"),
    ],
)
def test_a_document_with_somebody_on_it_stays_one(frame):
    assert _document("logo", frame) == {"logo"}


@pytest.mark.parametrize("size", [(720, 1600), (1206, 2622), (2400, 1080), (0, 0), None])
def test_a_picture_as_long_as_a_phone_screen_is_no_photograph_of_people(size):
    """A post or a player with a face on it is sure to show people. A chat scales it to a size no
    phone has, but not to another shape."""
    assert _document("screenshot_from_computer", SURE, size) == {"screenshot_from_computer"}


def test_a_head_bank_of_the_owner_is_not_the_one_this_was_measured_on():
    assert _document("logo", SURE, versions=HEADS | {"frame_kind": "owner-v1"}) == {"logo"}


def test_a_face_does_not_promote_an_unclassified_illustration_to_a_photo():
    """Painted portraits can score as people. The 'other' label already passes admission."""
    assert _document("other", SURE) == {"other"}
