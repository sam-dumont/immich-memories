"""Where a film's person stands on its photos: from the store, or read once with the outline model.

Any processor will do, and no description is needed. Without the model there are no bodies, so no
run of one person: one line in the log says so, and the film is what it would have been.
"""

from __future__ import annotations

import hashlib
import logging
import time
from collections.abc import Callable, Iterable, Iterator, Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from immich_memories.operations.cut_progress import StageUpdate, announce_stage
from immich_memories.photos.body_outlines import Body, body_of
from immich_memories.progress_text import Stage
from immich_memories.store.person_bodies import Asked, PersonBodies

if TYPE_CHECKING:
    from immich_memories.analysis.structure.person_runs import Candidate
    from immich_memories.api.models import Asset
    from immich_memories.db import Store
    from immich_memories.photos.body_model import BodyModel
    from immich_memories.photos.body_outlines import Box

__all__ = ["FilmBodies", "face_of"]

logger = logging.getLogger(__name__)

# So many are saved at once: what a run that is stopped has to read again.
_SAVED_AT_ONCE = 32
_TOLD_EVERY = 5.0


def _counted(photos: Sequence[Candidate]) -> Iterator[Candidate]:
    """The photos, the run told how many are done: a slow processor needs minutes for them."""
    last = time.monotonic()
    for done, photo in enumerate(photos):
        if done == 0 or time.monotonic() - last >= _TOLD_EVERY:
            last = time.monotonic()
            _tell(done, len(photos))
        yield photo
    _tell(len(photos), len(photos))


def _tell(done: int, total: int) -> None:
    announce_stage(StageUpdate(Stage.CUT_ONE_PERSON, done=done, total=total, verb="Reading"))


def face_of(read: Asset, person_id: str) -> Box | None:
    """Where a person's face is on a photo whose faces are known, in shares of it; None without
    exactly one."""
    found = [face for face in read.faces if face.person and face.person.id == person_id] or [
        face for person in read.people if person.id == person_id for face in person.faces
    ]
    if len(found) != 1 or not (found[0].image_width and found[0].image_height):
        return None
    face = found[0]
    return (
        face.bounding_box_x1 / face.image_width,
        face.bounding_box_y1 / face.image_height,
        face.bounding_box_x2 / face.image_width,
        face.bounding_box_y2 / face.image_height,
    )


class FilmBodies:
    """Whose face is where, and the body under it."""

    def __init__(
        self,
        model: Path,
        store: Store,
        read_preview: Callable[[str], bytes | None],
        with_boxes: Callable[[Asset], Asset],
    ) -> None:
        self._path, self._saved = model, PersonBodies(store)
        self._read_preview, self._with_boxes = read_preview, with_boxes
        self._model: BodyModel | None = None

    def ready(self) -> bool:
        """Whether bodies can be read here at all; says why not, once a film."""
        from immich_memories.photos.body_model import BodyModel

        try:
            self._model = BodyModel.open(self._path)
        except FileNotFoundError:
            logger.info(
                "No run of one person: the outline model isn't installed (`models fetch` gets it)"
            )
        except Exception as exc:  # noqa: BLE001 - a film never fails for an effect it can do without
            logger.warning(
                "No run of one person: the outline model can't be used (%s)", type(exc).__name__
            )
        return self._model is not None

    def face(self, asset: Asset, person_id: str) -> Box | None:
        """Where the person's face is, in shares of the photo; None without exactly one."""
        return face_of(self._with_boxes(asset), person_id)

    def bodies(self, photos: Sequence[Candidate]) -> dict[str, Body]:
        """The body under each photo's face, by photo; those who aren't whole on it are left out."""
        if self._model is None:
            return {}
        known = self._saved.known([photo.asset_id for photo in photos], self._model.key)
        found: dict[str, Body] = {}
        new: dict[Asked, Body | None] = {}
        saved, unread = True, 0
        for photo, asked, preview in self._previews(_counted(photos)):
            if asked in known:
                body = known[asked]
            else:
                try:
                    body = new[asked] = self._read(photo, preview)
                except Exception:  # WHY: one photo less to choose from, never the film
                    logger.debug("A photo's outline could not be read", exc_info=True)
                    unread += 1
                    continue
            if body is not None:
                found[photo.asset_id] = body
            if len(new) >= _SAVED_AT_ONCE:
                saved &= self._saved.keep(new, self._model.key)
                new = {}
        if new:
            saved &= self._saved.keep(new, self._model.key)
        if unread:
            logger.warning("%d photo(s) could not be read for a run of one person", unread)
        if not saved:
            logger.warning("Outlines can't be saved: the next film with them reads them again")
        return found

    def _previews(self, photos: Iterable[Candidate]) -> Iterator[tuple[Candidate, Asked, bytes]]:
        for photo in photos:
            preview = self._read_preview(photo.asset_id)
            if preview is not None:
                face = " ".join(f"{side:.4f}" for side in photo.face)
                yield (
                    photo,
                    Asked(photo.asset_id, face, hashlib.sha256(preview).hexdigest()),
                    preview,
                )

    def _read(self, photo: Candidate, preview: bytes) -> Body | None:
        import cv2
        import numpy as np

        assert self._model is not None  # noqa: S101
        picture = cv2.imdecode(np.frombuffer(preview, np.uint8), cv2.IMREAD_COLOR)
        if picture is None:
            raise ValueError("The preview is no picture")
        rows, columns = picture.shape[:2]
        return body_of(self._model.seen(picture), photo.face, (columns, rows))
