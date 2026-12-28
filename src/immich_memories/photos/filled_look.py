"""The look photos take in a film with effects: the screen filled wherever nobody pays for it.

One cost decides what a photo keeps. Each crop loses parts of people, and screen to the bands it
leaves; the crop that loses least is the one shown.

* A person is their head and shoulders, for the crop and for the move over it, and counts most in
  the middle: half a head costs far more than an elbow.
* A person counts by its size next to the largest one in the photo, and by how much of the film
  its person is in (`PictureFaces.weight`): a passer-by far behind neither forbids a crop nor
  bends one, a grandparent on one single photo is as large as anybody, and a baby stays next to
  a grown-up's face near the lens.
* An important face is never cut to fill the screen: when they don't all fit, there are bands.
* Any band costs something, since thin ones look like a mistake, and wide ones cost more. They
  show the photo's own background made light. With nobody in it, a photo is cropped at its centre.
* The move goes between this crop and a closer frame of it that still holds whoever the crop is
  for: them with what they ride or sit on where that is known, else heads and shoulders.

A picture may be enlarged a little, by a quarter at most. One that needs more is shown whole.
"""

from __future__ import annotations

import math
import random
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace

import numpy as np

from immich_memories.analysis.facts.framing_target import PictureFaces, faces_extent
from immich_memories.analysis.facts.subject_framing import FaceBox
from immich_memories.photos.ken_burns_moves import FilmSubject, pan_for_centre, planned_move
from immich_memories.photos.photo_looks import CropWindow, StillFraming
from immich_memories.photos.renderer import EASINGS, KenBurnsParams

__all__ = ["filled_framing"]

# What a crop pays to lose somebody as large as the photo's largest face, and so on down.
_SOMEBODY = 1.5
# Where the crop goes once its size is known: what losing part of the main person's outline costs,
# and half of somebody clearly less important, who is better in or out than cut by the edge.
_IN_ONE_PIECE = 1.5
_BEHIND, _HALF_IN = 0.5, 0.3
_NEVER = 1e3
# How much more a crop with bands may show to keep the main person in one piece.
_WIDER = 1.25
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
# How far around a head the move keeps somebody whose outline isn't known: a part of the shoulders
# above, whose outermost bit nobody misses.
_KEPT = 0.72
_IN_PLACE, _IN_PLACE_WHOLE = 1.04, 1.05
_LEAST_ZOOM = 1.007
# Pixels of the film drawn from one of the picture, at most, at the closest frame of its move.
_ENLARGED = 1.25
# A shorter shot travels less, so that it doesn't go faster.
_FULL_TRAVEL_SECONDS = 4.0
_LEAST_TRAVEL = 0.35
_WHOLE = CropWindow(0.0, 0.0, 1.0, 1.0)
_CENTRE = (0.5, 0.5)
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
        people = [
            _Person((f.x1, f.x2) if across else (f.y1, f.y2), weight, _along(f.outline, across))
            for f, weight in zip(self.faces, self.weights, strict=True)
        ]

        def cheapest(
            shares: Iterable[float], first: tuple[float, float] | None = None
        ) -> tuple[float, float]:
            best = (math.inf, 0.0, 1.0)
            for share in shares:
                starts = np.linspace(0.0, 1.0 - share, _PLACES)
                cost = _cost(people, starts, share, filling, across=across, first=first)
                at = int(np.argmin(cost))
                if cost[at] < best[0] - _EPS:
                    best = float(cost[at]), float(starts[at]), share
            return best[1:]

        # The heads alone say how much to show, then what's around the main one says where. With
        # bodies and bicycles in the first question, half the photos would shrink to fit them.
        first = cheapest(np.linspace(filling, 1.0, _SHAPES))
        share = first[1]
        fills = share <= filling + _EPS
        wider = [share] if fills else np.linspace(share, min(1.0, share * _WIDER), _SHAPES)
        start, share = cheapest(wider, first)
        window = (
            CropWindow(start, 0.0, share, 1.0) if across else CropWindow(0.0, start, 1.0, share)
        )
        return window, fills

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
    base = KenBurnsParams(1.0, _IN_PLACE_WHOLE, _CENTRE, _CENTRE, fps, duration, curve)
    return StillFraming(kept, _around(still, kept or _WHOLE, base), short_of_pixels=fills)


@dataclass(frozen=True, slots=True)
class _Person:
    """Somebody along the side that is cropped: their head, what losing them costs, and how far
    they reach where that is known."""

    head: tuple[float, float]
    weight: float
    reach: tuple[float, float] | None = None


def _along(
    box: tuple[float, float, float, float] | None, across: bool
) -> tuple[float, float] | None:
    if box is None:
        return None
    return (box[0], box[2]) if across else (box[1], box[3])


def _shown(start: np.ndarray, share: float, filling: float) -> tuple[np.ndarray, float]:
    """What is in view all the time: the small zoom of a crop with bands shows a little less of it.
    One that fills the screen has its own move checked."""
    if share <= filling + _EPS:
        return start, share
    closest = share / _IN_PLACE_WHOLE
    return start + (share - closest) / 2, closest


def _cost(
    people: Sequence[_Person],
    starts: np.ndarray,
    share: float,
    filling: float,
    *,
    across: bool,
    first: tuple[float, float] | None,
) -> np.ndarray:
    """What crops of ``share`` that start at ``starts`` lose, ``filling`` being a full screen.

    ``first`` is the crop the heads alone ask for, once it is known and only has to be placed.
    """
    aim = _weighted_middle([(person.head, person.weight) for person in people], 0.5)
    if people and not across:
        aim += _HEADROOM * share
    cost = _OFF_CENTRE * np.abs(starts + share / 2 - aim)
    edges, closest = _shown(starts, share, filling)
    if share > filling + _EPS:
        cost = cost + _ANY_BAND + _ALL_BANDS * (1 - filling / share)
    for person in people:
        lost = _somebody_lost(person.head, edges, closest, filling)
        cost = cost + person.weight * _SOMEBODY * lost
        if first is None:
            if person.weight >= _BEHIND:
                # No band costs as much as a part of an important face. WHY the crop itself and not
                # its small zoom: that one goes towards the heads and keeps them.
                cost = cost + _NEVER * _part_outside(person.head, starts, share)
            continue
        if person.reach is not None:
            cost = cost + _IN_ONE_PIECE * _part_outside(person.reach, edges, closest)
        if person.weight < _BEHIND:
            cost = cost + _HALF_IN * 4 * lost * (1 - lost)
        else:
            # Placed by the heads alone, this much of the face was gone. No outline and nobody
            # behind is worth more of it.
            gone = _part_outside(person.head, *_shown(np.asarray(first[0]), first[1], filling))
            cost = cost + _NEVER * np.maximum(
                0.0, _part_outside(person.head, edges, closest) - gone
            )
    return cost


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


def _shoulders(low: float, high: float, screen: float) -> float:
    """How far head and shoulders reach to each side of the middle of a head."""
    return max(high - low, min((high - low) * _ACROSS, screen * _OF_A_SCREEN)) / 2


def _somebody_lost(
    head: tuple[float, float], start: np.ndarray, share: float, screen: float
) -> np.ndarray:
    """The part of somebody's head and shoulders that is past the edges of start..start + share,
    where a full screen shows ``screen`` of the photo."""
    low, high = head
    reach = _shoulders(low, high, screen)
    middle = (low + high) / 2
    # What the photo itself cuts off was never there to lose, and makes the rest no dearer.
    left, right = max(0.0, middle - reach), min(1.0, middle + reach)

    def up_to(place: np.ndarray | float) -> np.ndarray:
        """How much of them is left of a place: most at the head, less and less to the sides."""
        aside = np.clip((place - middle) / reach, -1.0, 1.0)
        return 0.5 + aside - 0.5 * aside * np.abs(aside)

    kept = up_to(np.clip(start + share, left, right)) - up_to(np.clip(start, left, right))
    return up_to(right) - up_to(left) - kept


def _part_outside(span: tuple[float, float], start: np.ndarray, share: float) -> np.ndarray:
    """The part of a span past the edges of start..start + share."""
    low, high = span
    kept = np.minimum(high, start + share) - np.maximum(low, start)
    return 1 - np.clip(kept / max(high - low, _EPS), 0.0, 1.0)


def _move(
    still: _Picture, window: CropWindow, film: FilmSubject, *, fps: int, duration: float
) -> KenBurnsParams:
    """The planned move over a crop that fills the screen, closing in on whoever it is for."""
    # With several people the plan may pan from one to the next; here everybody stays in.
    one = _inside(still.main, window)[:1]
    planned = planned_move(
        still.seed_key,
        PictureFaces(one),
        film if film is FilmSubject.OTHER else FilmSubject.PERSON,
        fps=fps,
        duration=duration,
        portrait=window.height * still.size[1] > window.width * still.size[0],
    )
    paced = min(1.0, max(_LEAST_TRAVEL, duration / _FULL_TRAVEL_SECONDS))
    shorter = _part_of(planned, paced)
    return _around(still, window, shorter) if one else shorter


def _part_of(params: KenBurnsParams, part: float) -> KenBurnsParams:
    """The same zoom, going only part of its way."""
    start, end = params.zoom_start, params.zoom_end
    if end > start:
        return replace(params, zoom_end=start * (end / start) ** part)
    return replace(params, zoom_start=end * (start / end) ** part)


def _around(still: _Picture, window: CropWindow, params: KenBurnsParams) -> KenBurnsParams:
    """This zoom towards whoever the crop is for, no closer than holds them."""
    heads = _inside(still.main, window)
    kept = _inside([_kept(face, window) for face in still.main], window)
    # Somebody from edge to edge leaves no room, but a photo never stands still: then their outer
    # edge gives a little, and a head only where it fills the crop itself.
    least = max(_LEAST_ZOOM, min(_IN_PLACE, _closest(heads)))
    zoom = min(max(least, _closest(kept)), max(params.zoom_start, params.zoom_end))
    size = 1 / zoom
    known = any(face.outline is not None for face in still.main)
    aim = pan_for_centre(_aim(heads, kept, size, known=known), size)
    if params.zoom_end > params.zoom_start:
        return replace(params, zoom_end=zoom, pan_start=_CENTRE, pan_end=aim)
    return replace(params, zoom_start=zoom, pan_start=aim, pan_end=_CENTRE)


def _closest(boxes: Sequence[FaceBox]) -> float:
    """The closest zoom that still holds all of these."""
    return 1 / max(faces_extent(boxes)) if boxes else math.inf


def _aim(
    heads: Sequence[FaceBox], kept: Sequence[FaceBox], size: float, *, known: bool
) -> tuple[float, float]:
    """The middle of a view of ``size`` on these people: it holds what is ``kept`` of them, and
    their heads before anything else.

    Of somebody whose outline isn't known that is the head and shoulders, and the rest of them is
    somewhere below: the view goes as far down as it can.
    """
    if not kept:
        return _CENTRE
    left, right = min(box.x1 for box in kept), max(box.x2 for box in kept)
    top, bottom = min(box.y1 for box in kept), max(box.y2 for box in kept)
    x, y = (left + right) / 2, (top + (bottom if known else 1.0)) / 2
    for held in (kept, heads):
        x = _holding([(box.x1, box.x2) for box in held], x, size)
        y = _holding([(box.y1, box.y2) for box in held], y, size)
    return x, y


def _holding(spans: Sequence[tuple[float, float]], middle: float, size: float) -> float:
    """The middle nearest this one of a view that holds all the spans; what doesn't fit loses the
    same on both sides."""
    first = max(high for _, high in spans) - size / 2
    last = min(low for low, _ in spans) + size / 2
    return (first + last) / 2 if first > last else min(last, max(first, middle))


def _kept(face: FaceBox, window: CropWindow) -> FaceBox:
    """What the move keeps of somebody: them with what they are on, or head and shoulders."""
    if face.outline is not None:
        left, top, right, bottom = face.outline
        return replace(face, x1=left, y1=top, x2=right, y2=bottom)
    spans = []
    for low, high, whole in ((face.x1, face.x2, window.width), (face.y1, face.y2, window.height)):
        reach = max((high - low) / 2, _KEPT * _shoulders(low, high, whole))
        spans.append(((low + high) / 2 - reach, (low + high) / 2 + reach))
    (left, right), (top, bottom) = spans
    return replace(face, x1=left, y1=top, x2=right, y2=bottom)


def _inside(faces: Sequence[FaceBox], window: CropWindow) -> tuple[FaceBox, ...]:
    return tuple(box for box in (window.within(face) for face in faces) if box.area > 0)
