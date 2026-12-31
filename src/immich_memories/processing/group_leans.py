"""How far a picture, or a whole layout, may lean: as far as everything still shows.

The film's seed says to which side a form leans and how much of what it may (`LEAN`, from -1 to 1).
What it may is found by leaning it further and further: until less shows of a face or of what a
picture was taken of, a picture gets too small for its place, or pictures that stood clear of each
other touch.
A form can always stand straight, so a lean is never a reason to leave a picture out.
"""

from __future__ import annotations

import math
import random
from collections.abc import Callable, Iterator, Sequence
from itertools import combinations

import cv2
import numpy as np

from immich_memories.analysis.facts.subject_framing import FaceBox
from immich_memories.processing.group_curves import FRAME, between
from immich_memories.processing.group_scene import (
    LEAST_SEEN_CUT,
    NoPlace,
    Pose,
    Scene,
    ScenePicture,
    main_faces,
    turned,
)

__all__ = ["LEAN", "furthest", "leaning", "own_lean", "swung"]

LEAN = "lean"
# In degrees: less looks like a mistake, and more as if the picture was falling.
_LEANS = (2.0, 18.0)
# A picture without a face shows this share of its subject at the least, as at the corners of the
# mosaics whose balance was approved.
_LEAST_SHOWN = 0.3
_HALVINGS = 5
# Degrees a picture still turns as it comes to rest, whatever it leans there.
_SWINGS = 5.0
_LOOKS_EVERY = 0.1

_Fits = Callable[[float], bool]


def furthest(lean: float, fits: _Fits) -> float:
    """The degrees for this lean (-1 to 1), of all that this form `fits` in on that side."""
    side = -1 if lean < 0 else 1
    least, most = _LEANS
    if not fits(side * least):
        return 0.0
    if not fits(side * most):
        low, high = least, most
        for _ in range(_HALVINGS):
            middle = (low + high) / 2
            low, high = (middle, high) if fits(side * middle) else (low, middle)
        most = low
    degrees = between(least, most, abs(lean))
    # Now and then it fits further out and not here.
    while degrees > least and not fits(side * degrees):
        degrees = max(least, degrees - 1)
    return round(side * degrees, 2)


def own_lean(rng: random.Random, tilt: float) -> float:
    """What one picture of a form leans: no two the same, and none nearly straight beside others
    that lean a lot."""
    return tilt * rng.uniform(0.5, 1)


def swung(lean: float, here: float) -> float:
    """The lean of a picture on its way in, where `here` goes from 0 to 1: a little more of it."""
    return lean + math.copysign(_SWINGS, lean) * (1 - here) if lean else 0.0


def leaning(
    drawn: Callable[[float], Scene],
    pictures: Sequence[ScenePicture],
    canvas: tuple[float, float],
    lean: float,
) -> Scene:
    """The form at the angle this lean has there; `drawn` makes it at so many degrees. Raises
    `NoPlace` for pictures that have none even when it stands straight."""
    straight = drawn(0.0)
    before = [_Seen(scene, pictures, canvas) for scene in _moments(straight)]
    # In a form whose pictures lie over each other by themselves, two that touch are no fault.
    may_touch = any(seen.touch for seen in before)

    def fits(tilt: float) -> bool:
        try:
            now = (_Seen(scene, pictures, canvas) for scene in _moments(drawn(tilt)))
            return all(
                (may_touch or not seen.touch) and seen.shows_as_much_as(then)
                for seen, then in zip(now, before, strict=True)
            )
        except NoPlace:
            return False

    tilt = furthest(lean, fits)
    return drawn(tilt) if tilt else straight


def _moments(scene: Scene) -> Iterator[tuple[list[Pose], set[int]]]:
    """All through the form until its last picture stands: the pictures that are there, from the
    back to the front, and which of them stand still."""
    until = scene.stands[0] + FRAME
    for t in (*np.arange(0.0, until, _LOOKS_EVERY), until):
        after = {pose.index: pose for pose in scene.at(t + FRAME).poses}
        poses = [pose for pose in scene.at(t).poses if pose.presence >= 1]
        yield poses, {pose.index for pose in poses if _stands(pose, after.get(pose.index))}


def _stands(pose: Pose, after: Pose | None) -> bool:
    return after is not None and all(
        abs(getattr(pose, at) - getattr(after, at)) < 1e-6
        for at in ("x", "y", "width", "height", "angle")
    )


class _Seen:
    """One moment of a form: whether two of its pictures touch, and what shows of each that
    stands."""

    def __init__(
        self,
        moment: tuple[list[Pose], set[int]],
        pictures: Sequence[ScenePicture],
        canvas: tuple[float, float],
    ) -> None:
        poses, standing = moment
        whole = FaceBox(0.0, 0.0, 1.0, 1.0, named=False)
        screen = np.array([(0, 0), (canvas[0], 0), canvas, (0, canvas[1])], np.float32)
        outlines = [_on_screen(pose, whole) for pose in poses]
        self.touch = any(_shared(one, other) > 1 for one, other in combinations(outlines, 2))
        # By picture and part of it: the share that shows, and the least that has to.
        self._shown: dict[tuple[int, int], tuple[float, float]] = {}
        for n, pose in enumerate(poses):
            if pose.index not in standing:
                continue
            picture = pictures[pose.index]
            faces = main_faces(picture)
            subject = picture.thing and pose.crop.within(picture.thing)
            parts = [pose.crop.within(face) for face in faces] or [subject or whole]
            least = 1 - LEAST_SEEN_CUT if faces else _LEAST_SHOWN
            for number, part in enumerate(parts):
                box = _on_screen(pose, part)
                size = max(1e-6, part.area * pose.width * pose.height)
                hidden = max((_shared(box, over) for over in outlines[n + 1 :]), default=0.0)
                share = (_shared(box, screen) - hidden) / size
                self._shown[pose.index, number] = share, least

    def shows_as_much_as(self, straight: _Seen) -> bool:
        """Whether all that shows when it stands straight still does."""
        return all(
            share >= least or straight._shown.get(part, (0.0, 0.0))[0] < least
            for part, (share, least) in self._shown.items()
        )


def _on_screen(pose: Pose, part: FaceBox) -> np.ndarray:
    """The corners of a part of what a picture shows, on the screen."""
    corners = ((part.x1, part.y1), (part.x2, part.y1), (part.x2, part.y2), (part.x1, part.y2))
    around = (
        turned((x - 0.5) * pose.width, (y - 0.5) * pose.height, pose.angle) for x, y in corners
    )
    return np.array([(pose.x + x, pose.y + y) for x, y in around], np.float32)


def _shared(one: np.ndarray, other: np.ndarray) -> float:
    return cv2.intersectConvexConvex(one, other)[0]
