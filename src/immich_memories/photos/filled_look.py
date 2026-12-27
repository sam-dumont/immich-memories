"""The look photos take in a film with effects: the screen filled wherever nobody pays for it.

One cost decides what a photo keeps. Each crop loses parts of people, and screen to the bands it
leaves; the crop that loses least is the one shown.

* A person is their head and shoulders, for the crop and for the move over it, and counts most in
  the middle: half a head costs far more than an elbow.
* A person counts by its size next to the largest one in the photo, and by how much of the film
  its person is in (`PictureFaces.weight`): a passer-by far behind neither forbids a crop nor
  bends one, a grandparent on one single photo is as large as anybody, and a baby stays next to
  a grown-up's face near the lens.
* Any band costs something, since thin ones look like a mistake, and wide ones cost more. They
  show the photo's own background made light. With nobody in it, a photo is cropped at its centre.
* The move is checked too, not only the crop: a zoom or a pan that would push somebody past the
  edge gives way to a small zoom in place, aimed at the faces if it has to be.

A picture may be enlarged a little, by a quarter at most. One that needs more is shown whole.
"""

from __future__ import annotations

import math
import random
from collections.abc import Sequence
from dataclasses import dataclass, replace

import numpy as np

from immich_memories.analysis.facts.framing_target import PictureFaces, faces_extent
from immich_memories.analysis.facts.subject_framing import FaceBox
from immich_memories.photos.ken_burns_moves import FilmSubject, pan_for_centre, planned_move
from immich_memories.photos.photo_looks import CropWindow, StillFraming
from immich_memories.photos.renderer import EASINGS, KenBurnsParams, crop_window

__all__ = ["filled_framing"]

# What a crop pays to lose somebody as large as the photo's largest face, and so on down.
_SOMEBODY = 1.5
# A face box ends at the cheeks. Head, shoulders and elbows are five of them across. Close up they
# are half a screen, so that two people side by side still fill one.
_ACROSS, _OF_A_SCREEN = 5.0, 0.5
# Leaving any band, and a screen made of bands only. Set on two libraries' photos, looked at.
_ANY_BAND, _ALL_BANDS = 0.2, 0.4
# Between two crops as good, the one nearer the middle of the heads.
_OFF_CENTRE = 0.02
# Up and down, heads sit a little above the middle of the crop.
_HEADROOM = 0.08
_SHAPES, _PLACES = 45, 121
# Part of somebody that may pass the edge during the move.
_LOST = 0.04
_IN_PLACE, _IN_PLACE_WHOLE = 1.04, 1.05
_LEAST_ZOOM = 1.007
# Pixels of the film drawn from one of the picture, at most, at the closest frame of its move.
_ENLARGED = 1.25
# A shorter shot travels less, so that it doesn't go faster.
_FULL_TRAVEL_SECONDS = 4.0
_LEAST_TRAVEL = 0.35
# How much of its planned way a zoom goes: as much as leaves everybody in the picture.
_PARTS = (1.0, 0.75, 0.5, 0.25)
_WHOLE = CropWindow(0.0, 0.0, 1.0, 1.0)
_EPS = 1e-6


@dataclass(frozen=True, slots=True)
class _Picture:
    seed_key: str
    size: tuple[int, int]
    canvas: tuple[int, int]
    faces: tuple[FaceBox, ...]
    weights: tuple[float, ...]
    subject_ids: frozenset[str]

    @property
    def main(self) -> tuple[FaceBox, ...]:
        """The heads worth leaving a band for, which the move has to keep as well."""
        pairs = zip(self.faces, self.weights, strict=True)
        return tuple(face for face, weight in pairs if weight > 0)

    @property
    def shape(self) -> float:
        """How wide the picture is for its height, against the screen's own shape."""
        return (self.size[0] / self.size[1]) / (self.canvas[0] / self.canvas[1])

    def best_crop(self) -> tuple[CropWindow, bool]:
        """The crop that costs least, and whether it fills the screen."""
        across = self.shape >= 1
        filling = min(self.shape, 1 / self.shape)
        heads = [
            ((f.x1, f.x2) if across else (f.y1, f.y2), weight)
            for f, weight in zip(self.faces, self.weights, strict=True)
        ]
        middle = _weighted_middle(heads, 0.5)
        best = (math.inf, 0.0, 1.0)
        for share in np.linspace(filling, 1.0, _SHAPES):
            starts = np.linspace(0.0, 1.0 - share, _PLACES)
            aim = middle if across or not heads else middle + _HEADROOM * share
            cost = _OFF_CENTRE * np.abs(starts + share / 2 - aim)
            edges, closest = starts, share
            if share > filling + _EPS:
                cost = cost + _ANY_BAND + _ALL_BANDS * (1 - filling / share)
                # The small zoom it gets shows a little less. One that fills has its move checked.
                closest = share / _IN_PLACE_WHOLE
                edges = starts + (share - closest) / 2
            for head, weight in heads:
                cost = cost + weight * _SOMEBODY * _somebody_lost(head, edges, closest, filling)
            at = int(np.argmin(cost))
            if cost[at] < best[0] - _EPS:
                best = float(cost[at]), float(starts[at]), float(share)
        _, start, share = best
        window = (
            CropWindow(start, 0.0, share, 1.0) if across else CropWindow(0.0, start, 1.0, share)
        )
        return window, share <= filling + _EPS

    def enlarged(self, window: CropWindow, closest: float) -> bool:
        """Whether the closest frame of a move over this crop enlarges the picture too much."""
        wide, high = window.width * self.size[0], window.height * self.size[1]
        shown = min(self.canvas[0], self.canvas[1] * wide / high)
        return wide * _ENLARGED < shown * closest - 1


def filled_framing(
    seed_key: str,
    faces: PictureFaces,
    film: FilmSubject,
    picture: tuple[int, int],
    canvas: tuple[int, int],
    *,
    fps: int,
    duration: float,
) -> StillFraming:
    """What a still of ``picture`` pixels keeps under this look, and the move over it."""
    seen_faces = tuple(face for face in faces.faces if face.area > 0)
    weights = tuple(_counted(faces.weight(face)) for face in seen_faces)
    still = _Picture(seed_key, picture, canvas, seen_faces, weights, faces.subject_ids)
    window, fills = still.best_crop()
    if fills:
        params = _move(still, window, film, fps=fps, duration=duration)
        if not still.enlarged(window, max(params.zoom_start, params.zoom_end)):
            return StillFraming(window, params, fills=True)
    kept = None if fills or still.enlarged(window, _IN_PLACE_WHOLE) else window
    # Every curve of the app's moves from the first frame to the last; which one is the photo's own.
    curve = random.Random(f"{seed_key}|easing").choice(EASINGS)
    base = KenBurnsParams(fps=fps, duration=duration, easing=curve)
    return StillFraming(
        kept, _in_place(base, still.main, kept or _WHOLE, _IN_PLACE_WHOLE), short_of_pixels=fills
    )


def _counted(weight: float) -> float:
    """What a head adds to the cost: how far it is above one that isn't worth any band.

    WHY not the weight itself: three riders far behind, not worth a band each, added up to one
    and made the rider in front small.
    """
    return max(0.0, weight - _ANY_BAND) / (1 - _ANY_BAND)


def _weighted_middle(heads: Sequence[tuple[tuple[float, float], float]], nobody: float) -> float:
    total = sum(weight for _, weight in heads)
    if not total:
        return nobody
    return sum(weight * (low + high) / 2 for (low, high), weight in heads) / total


def _somebody_lost(
    head: tuple[float, float], start: np.ndarray, share: float, screen: float
) -> np.ndarray:
    """The part of somebody's head and shoulders that is past the edges of start..start + share,
    where a full screen shows ``screen`` of the photo."""
    low, high = head
    reach = max(high - low, min((high - low) * _ACROSS, screen * _OF_A_SCREEN)) / 2
    middle = (low + high) / 2
    # What the photo itself cuts off was never there to lose, and makes the rest no dearer.
    left, right = max(0.0, middle - reach), min(1.0, middle + reach)

    def up_to(place: np.ndarray | float) -> np.ndarray:
        """How much of them is left of a place: most at the head, less and less to the sides."""
        aside = np.clip((place - middle) / reach, -1.0, 1.0)
        return 0.5 + aside - 0.5 * aside * np.abs(aside)

    kept = up_to(np.clip(start + share, left, right)) - up_to(np.clip(start, left, right))
    return up_to(right) - up_to(left) - kept


def _move(
    still: _Picture, window: CropWindow, film: FilmSubject, *, fps: int, duration: float
) -> KenBurnsParams:
    """The planned move over a crop that fills the screen, or a gentler one that keeps the faces."""
    seen = _inside(still.main, window)
    if film is not FilmSubject.OTHER:
        film = FilmSubject.PERSON if len(seen) < 2 else FilmSubject.GROUP
    planned = planned_move(
        still.seed_key,
        PictureFaces(seen, still.subject_ids),
        film,
        fps=fps,
        duration=duration,
        portrait=window.height * still.size[1] > window.width * still.size[0],
    )
    paced = min(1.0, max(_LEAST_TRAVEL, duration / _FULL_TRAVEL_SECONDS))
    for part in _PARTS:
        shorter = _part_of(planned, paced * part)
        if _lost(shorter, still.main, window) <= _LOST:
            return shorter
    return _in_place(planned, still.main, window, _IN_PLACE)


def _part_of(params: KenBurnsParams, part: float) -> KenBurnsParams:
    """The same zoom, going only part of its way."""
    start, end = params.zoom_start, params.zoom_end
    if end > start:
        return replace(params, zoom_end=start * (end / start) ** part)
    return replace(params, zoom_start=end * (start / end) ** part)


def _in_place(
    params: KenBurnsParams, heads: Sequence[FaceBox], window: CropWindow, zoom: float
) -> KenBurnsParams:
    """A small zoom on the middle, or on the faces when somebody is too near the edge."""
    middle = (0.5, 0.5)
    centred = replace(params, zoom_start=1.0, zoom_end=zoom, pan_start=middle, pan_end=middle)
    if _lost(centred, heads, window) <= _LOST:
        return centred
    seen = _inside(heads, window)
    # Faces from edge to edge leave next to no room, but a photo never stands still.
    zoom = max(_LEAST_ZOOM, min(zoom, 1 / max(faces_extent(seen))))
    size = 1 / zoom
    # On their middle, so faces that can't all stay whole lose the same on both sides.
    aim = pan_for_centre(_middle(seen), size)
    return replace(centred, zoom_end=zoom, pan_start=aim, pan_end=aim)


def _lost(params: KenBurnsParams, heads: Sequence[FaceBox], window: CropWindow) -> float:
    """The largest part of somebody the move takes from the crop at any moment, across or down."""
    lost = 0.0
    for step in range(21):
        x, y, size = crop_window(params, step / 20)
        for face in heads:
            for head, edge, whole, at in (
                ((face.x1, face.x2), window.left, window.width, x),
                ((face.y1, face.y2), window.top, window.height, y),
            ):
                start, share = edge + (at - size / 2) * whole, size * whole
                moving = _somebody_lost(head, np.asarray(start), share, share)
                resting = _somebody_lost(head, np.asarray(edge), whole, share)
                lost = max(lost, float(moving - resting))
    return lost


def _inside(faces: Sequence[FaceBox], window: CropWindow) -> tuple[FaceBox, ...]:
    return tuple(box for box in (window.within(face) for face in faces) if box.area > 0)


def _middle(faces: Sequence[FaceBox]) -> tuple[float, float]:
    return (
        (min(face.x1 for face in faces) + max(face.x2 for face in faces)) / 2,
        (min(face.y1 for face in faces) + max(face.y2 for face in faces)) / 2,
    )
