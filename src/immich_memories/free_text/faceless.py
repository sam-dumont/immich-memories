"""Which pictures hold nobody, by the faces Immich detected."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Protocol

from immich_memories.free_text.library import LibraryPicture

# What neither evidence can rule out, said on every "no people" pool rather than promised away.
_UNSEEN = "a person no face detector and no caption caught can still be in frame"


class FaceReader(Protocol):
    """Immich's face detection, for pictures whose faces no preparation read (#2327)."""

    def face_counts(self, asset_ids: Sequence[str]) -> Mapping[str, int]:
        """How many faces each picture holds; a picture whose read failed is left out."""
        ...


def faceless(
    pictures: Sequence[LibraryPicture], faces: FaceReader | None
) -> tuple[list[LibraryPicture], str]:
    """The pictures with no detected face, and the rule's words on how that was known.

    A picture whose faces no preparation read is read now when `faces` can (#2327): unknown is
    never zero. One that still could not be read stays, judged by its caption, and is counted.
    """
    unread = [picture.asset_id for picture in pictures if picture.face_count is None]
    counts = faces.face_counts(unread) if faces is not None and unread else {}
    known = [
        replace(picture, face_count=counts[picture.asset_id])
        if picture.asset_id in counts
        else picture
        for picture in pictures
    ]
    kept = [picture for picture in known if not picture.face_count]
    said = ["no detected face"]
    if counts:
        said.append(f"faces read now for {len(counts)} pictures")
    if unknown := len(unread) - len(counts):
        said.append(
            f"{unknown} picture's faces could not be read"
            if unknown == 1
            else f"{unknown} pictures' faces could not be read"
        )
    said.append(_UNSEEN)
    return kept, "; " + "; ".join(said)
