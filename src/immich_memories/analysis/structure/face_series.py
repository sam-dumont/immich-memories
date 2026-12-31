"""Which photos show a person's face through time, one after the other: a clear face from the front
every few days, evenly over the whole period.

The faces come from Immich and their eyes from `photos.face_eyes`. Nothing here knows the person:
what is clear for them is measured on their own other faces, so that glasses, small eyes or dark
skin don't count against anybody.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from itertools import pairwise
from statistics import median

from immich_memories.photos.face_eyes import SeenEyes
from immich_memories.processing.face_run import Face

__all__ = [
    "FacePhoto",
    "MOST_FACES",
    "clear_faces",
    "face_series",
    "plain_faces",
    "readable_faces",
    "shows_the_face",
]

# One in six days of a year. A longer life has as many, further apart.
MOST_FACES = 61
# So many equal parts of the period have a face each. One without is skipped when so many faces
# are left and no two of them are further apart than this, in parts; else time doesn't pass evenly.
_PARTS, _LEAST_WITH_A_GAP, _WIDEST_GAP = 12, 30, 2
# From the front, nearly upright, not burnt out, and near enough to fill the
# screen: how far the nose may be from the middle, degrees, shares, and pixels between the eyes.
_TURNED, _LEANS, _BURNT, _APART = 0.3, 20.0, 0.05, 70.0
# More of the screen than this isn't left to a photo that ends on it.
_BARE = 0.2
# Dark glasses are less dark than the person's own open eyes; closed eyes are flatter than those, and
# a face in the dark is darker than theirs usually is, by the same share.
_DARK, _OPEN = 0.8, 0.6


@dataclass(frozen=True, slots=True)
class FacePhoto:
    """A photo of the person. `apart` is how many pixels of it are between the eyes, and `bare` how
    much of the screen it leaves empty with the eyes at their places (`face_run.bare_share`)."""

    asset_id: str
    taken: datetime
    starred: bool
    seen: SeenEyes
    apart: float
    bare: float

    @property
    def on_the_screen(self) -> Face:
        """What a run needs to draw it."""
        seen = self.seen
        return Face((seen.left, seen.right), seen.light, seen.tint)


def clear_faces(faces: Sequence[FacePhoto]) -> list[FacePhoto]:
    """Those that show the person from the front with open eyes, at places we are sure of. The eyes
    are open when they look so as they are, or without the lights that shine in them."""
    plain = plain_faces(faces)
    without = _with_open_eyes(faces, lambda seen: (seen.dark, seen.open))
    return [face for face in faces if face in plain or face in without]


def readable_faces(faces: Sequence[FacePhoto]) -> list[FacePhoto]:
    """Those anybody would know, whichever way they look: neither burnt out nor in the dark beside
    this person's other faces."""
    return [face for face in faces if face.seen.burnt < _BURNT and _has_light(face, faces)]


def _has_light(face: FacePhoto, others: Sequence[FacePhoto]) -> bool:
    """What is too dark is said by those others: skin has no light of its own to go by."""
    return not others or face.seen.light >= _OPEN * median(other.seen.light for other in others)


def plain_faces(faces: Sequence[FacePhoto]) -> list[FacePhoto]:
    """Those whose eyes look open as they are. With a window in it an open eye may not, and then
    another face of the same days is the better picture."""
    return _with_open_eyes(faces, lambda seen: seen.with_lights)


def _with_open_eyes(
    faces: Sequence[FacePhoto], look: Callable[[SeenEyes], tuple[float, float]]
) -> list[FacePhoto]:
    straight = [face for face in faces if shows_the_face(face, faces)]
    if not straight:
        return []
    dark, opened = _own(straight, look)
    return [
        face
        for face in straight
        if look(face.seen)[0] >= _DARK * dark and look(face.seen)[1] >= _OPEN * opened
    ]


def shows_the_face(face: FacePhoto, others: Sequence[FacePhoto]) -> bool:
    """Whether the face can be shown at all, beside the others of this person; its eyes may look
    down."""
    front = [other for other in others if _from_the_front(other)]
    return _from_the_front(face) and _has_light(face, front)


def _from_the_front(face: FacePhoto) -> bool:
    seen = face.seen
    return (
        seen.settled
        and abs(seen.turned) < _TURNED
        and abs(seen.leans) < _LEANS
        and seen.burnt < _BURNT
        and face.apart >= _APART
        and face.bare < _BARE
    )


def _own(
    faces: Sequence[FacePhoto], look: Callable[[SeenEyes], tuple[float, float]]
) -> tuple[float, float]:
    """How dark and how open this person's eyes are on most of their photos."""
    looks = [look(face.seen) for face in faces]
    return median(dark for dark, _ in looks), median(opened for _, opened in looks)


def face_series(
    faces: Sequence[FacePhoto], since: datetime, until: datetime, last: FacePhoto
) -> list[FacePhoto]:
    """The clearest face of every few days between these dates, in order, up to the `last`; none when
    too much of the period has no clear face."""
    clear = [face for face in clear_faces(faces) if since <= face.taken < last.taken]
    span = (until - since).total_seconds()

    def part(face: FacePhoto, parts: int) -> int:
        return int((face.taken - since).total_seconds() / span * parts)

    if not clear:
        return []
    plain = [face for face in plain_faces(faces) if since <= face.taken < last.taken]
    own = _own(plain or clear, lambda seen: seen.with_lights)
    best: dict[int, FacePhoto] = {}
    for face in sorted(clear, key=lambda one: (one not in plain, -_worth(one, own), one.asset_id)):
        best.setdefault(part(face, MOST_FACES), face)
    best.pop(part(last, MOST_FACES), None)
    run = [*sorted(best.values(), key=lambda one: (one.taken, one.asset_id)), last]
    every_part = len({part(face, _PARTS) for face in run}) == _PARTS
    times = [since, *(face.taken for face in run), until]
    widest = max(after - before for before, after in pairwise(times))
    if widest > (until - since) / _PARTS * _WIDEST_GAP:
        return []
    return run if every_part or len(run) >= _LEAST_WITH_A_GAP else []


def _worth(face: FacePhoto, own: tuple[float, float]) -> float:
    seen, (dark, opened) = face.seen, own
    return (
        2 * min(1.0, seen.with_lights[0] / dark)
        + 2 * min(1.0, seen.with_lights[1] / opened)
        - 2 * abs(seen.turned)
        - abs(seen.leans) / 25
        + min(face.apart, 300) / 300
        + 0.4 * face.starred
        - 3 * face.bare
    )
