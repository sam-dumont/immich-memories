"""Looks for a person's face through time, for a film about them: their whole life so far, or one
year from birthday to birthday.

The run ends on the last photo of the film on which their face is clear, and that photo stays where
it is. The faces before it are photos the film left out. The eyes are looked for on a few photos of
every few days, and on more of them only where none is clear.
"""

from __future__ import annotations

import logging
from collections import Counter, defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, time
from typing import Protocol

from immich_memories.analysis.reading.case import Case
from immich_memories.analysis.structure.face_series import (
    MOST_FACES,
    FacePhoto,
    face_series,
    plain_faces,
    readable_faces,
    shows_the_face,
)
from immich_memories.analysis.structure.person_search import all_along, the_person
from immich_memories.api.models import Asset
from immich_memories.operations.cut_progress import StageUpdate, announce_stage
from immich_memories.photos.body_outlines import Box
from immich_memories.photos.face_eyes import SeenEyes
from immich_memories.processing.face_run import bare_share
from immich_memories.progress_text import Stage

__all__ = ["Eyes", "FaceSearch", "whose_time"]

logger = logging.getLogger(__name__)

# So many photos of the same few days are looked at in one go, so many times at most.
_AT_ONCE, _TIMES = 6, 4
# And so many in all, saved readings included: the next film then chooses the same faces.
_MOST_READ = 450
# A smaller face can't be near enough: its eyes are less than half its width apart.
_LEAST_FACE = 140
_MOST_TRIES = 6


class Eyes(Protocol):
    """Where faces and their eyes are on a photo (`runtime.film_faces`)."""

    def ready(self) -> bool: ...

    def face(self, asset: Asset, person_id: str, /) -> Box | None: ...

    def eyes(self, asset: Asset, face: Box, /) -> SeenEyes | None: ...


def whose_time(
    case: Case, shots: Sequence[Asset], photos: Sequence[Asset]
) -> tuple[str, datetime, datetime] | None:
    """Who the film follows and from when to when, if it is their life so far or a year of it."""
    if case.product != "person_spotlight" or len(case.people) != 1 or len(case.ranges) != 1:
        return None
    [period] = case.ranges
    asked = case.resolved_person_condition
    # One person can have several ids, one for each account: the one most of the photos carry.
    ids = asked.leaf_values if asked else ()
    times = Counter(row.id for photo in photos for row in photo.people if row.id in ids)
    person = max(times, key=lambda one: (times[one], one)) if times else the_person(shots, photos)
    if person is None:
        return None
    if not case.celebrated_birthday:
        born = next(
            (row.birth_date for shot in shots for row in shot.people if row.id == person), None
        )
        if born is None or period.start.date() > born.date():
            return None
    return (
        person,
        datetime.combine(period.start, time.min),
        datetime.combine(period.end, time.max),
    )


@dataclass(slots=True)
class FaceSearch:
    """One film's search. `shots` are the film's own photos that may end a run, in its order."""

    shots: Sequence[Asset]
    photos: Sequence[Asset]
    canvas: tuple[int, int]
    eyes: Eyes
    may_show: Callable[[Asset], bool]
    copies: Callable[[str, str], bool]

    def found(self, person: str, since: datetime, until: datetime) -> list[FacePhoto]:
        """The faces in order, the last one on a photo of the film; none when there is no run."""
        if not self.eyes.ready():
            return []
        read = self._read(self._parts(person, since, until), person)
        last = self._last(person, read)
        if last is None:
            logger.info("No run of faces: no photo of the film shows the person's face clearly")
            return []
        run = self._shown(read, last, since, until)
        if not run:
            logger.info("No run of faces: too much of the time has no clear face to show")
            return []
        logger.info("A run of %d faces, from %d that were read", len(run), len(read))
        return run

    def clear(self, person: str, since: datetime, until: datetime) -> dict[str, Box]:
        """Where their face is on every photo, the film's own too, that shows it with light
        enough beside their other faces, and nobody else."""
        if not self.eyes.ready():
            return {}
        alone = replace(self, photos=[photo for photo in self.photos if _alone(photo)])
        read = alone._read(alone._parts(person, since, until), person)
        read += [face for shot in self.shots if _alone(shot) and (face := self._face(shot, person))]
        by_id = {asset.id: asset for asset in (*self.photos, *self.shots)}
        places = {
            face.asset_id: self.eyes.face(by_id[face.asset_id], person)
            for face in readable_faces(read)
        }
        return {key: box for key, box in places.items() if box is not None}

    def _shown(
        self, read: Sequence[FacePhoto], last: FacePhoto, since: datetime, until: datetime
    ) -> list[FacePhoto]:
        """The best series that ends on this one, of photos the film may show."""
        by_id = {asset.id: asset for asset in self.photos}
        allowed: dict[str, bool] = {}
        for _ in range(_MOST_TRIES):
            faces = face_series(read, since, until, last)[:-1]
            shown: list[str] = []
            for face in faces:
                key = face.asset_id
                if key not in allowed:
                    allowed[key] = self.may_show(by_id[key])
                if allowed[key] and not any(self.copies(key, other) for other in shown):
                    shown.append(key)
            if len(shown) == len(faces):
                return [*faces, last] if faces else []
            # A different photo of the same days may replace a refusal or a copy.
            skipped = {face.asset_id for face in faces} - set(shown)
            read = [face for face in read if face.asset_id not in skipped]
        return []

    def _last(self, person: str, read: Sequence[FacePhoto]) -> FacePhoto | None:
        """The film's last photo with the face from the front. They may look down at a cake: there
        is time to see it."""
        for shot in reversed(self.shots):
            face = self._face(shot, person)
            if face is not None and shows_the_face(face, read):
                return face
        return None

    def _parts(self, person: str, since: datetime, until: datetime) -> list[list[Asset]]:
        """The photos of the person in as many parts of the time as a run has faces."""
        parts: dict[int, list[Asset]] = defaultdict(list)
        for asset in self.photos:
            if since <= _clock(asset) <= until and any(row.id == person for row in asset.people):
                parts[int((_clock(asset) - since) / (until - since) * MOST_FACES)].append(asset)
        return [
            sorted(all_along(parts[part]), key=lambda asset: not asset.is_favorite)
            for part in sorted(parts)
        ]

    def _read(self, parts: Sequence[Sequence[Asset]], person: str) -> list[FacePhoto]:
        read: list[FacePhoto] = []
        open_parts = list(enumerate(parts))
        by_part: dict[int, set[str]] = defaultdict(set)
        looked = 0
        for turn in range(_TIMES):
            at_most = looked + sum(
                len(photos[turn * _AT_ONCE :][:_AT_ONCE]) for _, photos in open_parts
            )
            for number, photos in open_parts:
                # A slow processor needs minutes for them.
                announce_stage(
                    StageUpdate(
                        Stage.CUT_ONE_PERSON,
                        done=looked,
                        total=min(at_most, _MOST_READ),
                        verb="Reading",
                    )
                )
                some = photos[turn * _AT_ONCE : (turn + 1) * _AT_ONCE][: _MOST_READ - looked]
                looked += len(some)
                for asset in some:
                    face = self._face(asset, person)
                    if face is not None:
                        read.append(face)
                        by_part[number].add(face.asset_id)
            plain = {face.asset_id for face in plain_faces(read)}
            open_parts = [
                (number, photos)
                for number, photos in open_parts
                if not by_part[number] & plain and len(photos) > (turn + 1) * _AT_ONCE
            ]
        return read

    def _face(self, asset: Asset, person: str) -> FacePhoto | None:
        width, height = asset.width, asset.height
        if not (width and height):
            return None
        box = self.eyes.face(asset, person)
        if box is None or (box[2] - box[0]) * width < _LEAST_FACE:
            return None
        seen = self.eyes.eyes(asset, box)
        if seen is None:
            return None
        return FacePhoto(
            asset.id,
            _clock(asset),
            asset.is_favorite,
            seen,
            _apart(seen, (width, height)),
            bare_share((seen.left, seen.right), (width, height), self.canvas),
        )


def _alone(asset: Asset) -> bool:
    return len(asset.people) == 1 and not asset.faces


def _apart(seen: SeenEyes, size: tuple[int, int]) -> float:
    (left, down), (right, further_down) = seen.left, seen.right
    return float(abs(complex((right - left) * size[0], (further_down - down) * size[1])))


def _clock(asset: Asset) -> datetime:
    return asset.local_taken_at.replace(tzinfo=None)
