"""The look photos take in a film with effects: the screen filled wherever nobody pays for it.

One cost decides what a photo keeps, for every photo. A crop pays for the bands it leaves on the
screen, and for what it leaves out of the photo; the crop that pays least is the one shown.

* No face is ever cut or left out of somebody who counts: by the size next to the largest one in
  the photo, or by how much of the film its person is in (`PictureFaces.weight`). A passer-by far
  behind counts for nothing. The rest of the head, up to its crown, costs what a person costs: the
  crop moves up for it, and leaves bands only where a lot of it would go.
* A person is their head and shoulders, with all they reach and what they ride where that is known.
  Up and down they go on to the waist: what they wear or hold is there. That moves the crop, and
  never makes a band: a crop that needs one for it goes by head and shoulders alone.
* The surroundings count where there is something to see, so a wall or a sky is cheap to lose
  (`photos.surroundings`). A little less of them costs next to nothing, most of them a lot.
* Any band costs something, since thin ones look like a mistake, and wide ones cost more. They
  show the photo's own background made light. With nobody who counts in it, a photo the film goes
  through into its next one fills the screen around its opening instead.
* Whatever the photo was taken of costs what a person's reach does, the less the more of it the
  people in it are already.
* The move goes between this crop and a closer frame of it that still holds whoever the crop is
  for: them with what they ride or sit on where that is known, else heads and shoulders.

How many pixels a photo has decides nothing: a small one is enlarged between two strips as well, and
looks no sharper there.
"""

from __future__ import annotations

import math
import random
from collections.abc import Sequence
from dataclasses import dataclass, replace

import numpy as np

from immich_memories.analysis.facts.framing_target import (
    PictureFaces,
    Surroundings,
    faces_extent,
)
from immich_memories.analysis.facts.subject_framing import FaceBox
from immich_memories.photos.ken_burns_moves import (
    FilmSubject,
    pan_for_centre,
    planned_move,
    whole_head,
)
from immich_memories.photos.photo_looks import CropWindow, StillFraming
from immich_memories.photos.renderer import EASINGS, KenBurnsParams, crop_window

__all__ = ["filled_framing"]

# What a crop pays against a screen made of bands only, which costs 1: for leaving any band at all,
# and for somebody as large as the photo's largest face.
_ANY_BAND, _SOMEBODY = 0.15, 0.9
# For everything there is to see around them, and how much dearer it gets the more of it is gone:
# squared, half of it costs a quarter.
_SURROUNDINGS, _DEARER = 0.8, 2
_NEVER = 1e3
# A person less important than this part of the most important one asks for nothing.
_COUNTS = 0.2
# A face box ends at the cheeks. Head, shoulders and elbows are five of them across. Close up they
# are half a screen, so that two people side by side still fill one.
_ACROSS, _OF_A_SCREEN = 5.0, 0.5
# Between two crops as good, the one nearer the middle of the heads.
_OFF_CENTRE = 0.001
# Up and down, heads sit a little above the middle of the crop.
_HEADROOM = 0.08
# From the crown to the waist, in heights of the face.
_TO_THE_WAIST = 4.0
_SHAPES, _PLACES = 45, 121
# How far around a head the move keeps somebody whose outline isn't known: a part of the shoulders
# above, whose outermost bit nobody misses.
_KEPT = 0.72
_IN_PLACE, _IN_PLACE_WHOLE = 1.04, 1.05
_LEAST_ZOOM = 1.007
# A shorter shot travels less, so that it doesn't go faster.
_FULL_TRAVEL_SECONDS = 4.0
_LEAST_TRAVEL = 0.35
_CENTRE = (0.5, 0.5)
_EPS = 1e-6


@dataclass(frozen=True, slots=True)
class _Picture:
    seed_key: str
    size: tuple[int, int]
    canvas: tuple[int, int]
    faces: tuple[FaceBox, ...]
    weights: tuple[float, ...]
    surroundings: Surroundings
    opening: FaceBox | None = None
    thing: FaceBox | None = None
    crowns: bool = True

    @property
    def main(self) -> tuple[FaceBox, ...]:
        """The faces worth leaving a band for, which the move has to keep as well; without any,
        the opening the film goes through, or the thing it was taken of."""
        pairs = zip(self.faces, self.weights, strict=True)
        faces = tuple(face for face, weight in pairs if weight > 0)
        return faces or tuple(filter(None, [self.opening or self.thing]))

    @property
    def heads(self) -> tuple[FaceBox, ...]:
        """The same with the whole head of each."""
        return tuple(self.head(box) if box in self.faces else box for box in self.main)

    def head(self, face: FaceBox) -> FaceBox:
        """What the crop pays for when it cuts into it."""
        return whole_head(face) if self.crowns else face

    @property
    def shape(self) -> float:
        """How wide the picture is for its height, against the screen's own shape."""
        return (self.size[0] / self.size[1]) / (self.canvas[0] / self.canvas[1])

    def best_crop(self) -> tuple[CropWindow, bool]:
        """The crop that costs least, and whether it fills the screen."""
        across = self.shape >= 1
        filling = min(self.shape, 1 / self.shape)
        people = [
            _Person(
                _side(f, across), _side(self.head(f), across), weight, _along(f.outline, across)
            )
            for f, weight in zip(self.faces, self.weights, strict=True)
            if weight > 0
        ]
        # When there are people, only they can justify bands. The rest of the subject
        # can move the crop within that space, even when it cannot all fit.
        limit = 1.0
        if self.thing is not None:
            reach = _side(self.thing, across)
            shown = max((_reaches(person) for person in people), default=0.0)
            if (weight := 1 - shown / max(reach[1] - reach[0], _EPS)) > 0:
                if people:
                    _, limit = self._cheapest(people, filling, across=across)
                people.append(_Person(None, reach, weight, reach))
        start, share = self._cheapest(people, filling, across=across, limit=limit)
        if not across and self.faces:
            lower, narrower = self._cheapest(people, filling, across=across, to_the_waist=True)
            if narrower <= share + _EPS:
                start, share = self._waist(start, share, lower, narrower)
        window = (
            CropWindow(start, 0.0, share, 1.0) if across else CropWindow(0.0, start, 1.0, share)
        )
        return window, share <= filling + _EPS

    def _waist(
        self, start: float, share: float, lower: float, narrower: float
    ) -> tuple[float, float]:
        """Keep a complete subject when it already fits with every head."""
        thing = self.thing
        if thing is None or start > thing.y1 or thing.y2 > start + share:
            return lower, narrower
        if any(start > head.y1 or head.y2 > start + share for head in self.heads):
            return lower, narrower
        if narrower < share:
            if lower > thing.y1 or lower + narrower < thing.y2:
                return start, share
            return lower, narrower
        return min(thing.y1, max(thing.y2 - share, lower)), share

    def _cheapest(
        self,
        people: Sequence[_Person],
        filling: float,
        *,
        across: bool,
        to_the_waist: bool = False,
        limit: float = 1.0,
    ) -> tuple[float, float]:
        """Where the crop that costs least starts, and its share of the side that is cropped."""
        side = 0 if across else 1
        around = self.surroundings[side]
        cost, start, share = math.inf, 0.0, 1.0
        shares = np.linspace(filling, 1.0, _SHAPES)
        middle = 0.5
        if self.opening is not None:
            # Gone through on a full screen only, so all that is open is where the crop lies.
            around, shares = Surroundings()[side], shares[:1]
            middle = sum(_along(self.opening.outline, across) or (0.5, 0.5)) / 2
        for shown in shares:
            if shown > limit:
                break
            starts = np.linspace(0.0, 1.0 - shown, _PLACES)
            costs = _cost(
                people,
                around,
                starts,
                shown,
                filling,
                across=across,
                nobody=middle,
                to_the_waist=to_the_waist,
            )
            at = int(np.argmin(costs))
            if costs[at] < cost - _EPS:
                cost, start, share = float(costs[at]), float(starts[at]), float(shown)
        return start, share


def filled_framing(
    seed_key: str,
    faces: PictureFaces,
    film: FilmSubject,
    picture: tuple[int, int],
    canvas: tuple[int, int],
    *,
    fps: int,
    duration: float,
    crowns: bool = True,
) -> StillFraming:
    """What a still of ``picture`` pixels keeps under this look, and the move over it. Without
    ``crowns`` a head ends at the brow, as the film's shape is voted for."""
    seen_faces = tuple(face for face in faces.faces if face.area > 0)
    weights = tuple(_counted(faces.weight(face)) for face in seen_faces)
    still = _Picture(
        seed_key,
        picture,
        canvas,
        seen_faces,
        weights,
        faces.surroundings,
        crowns=crowns,
    )
    still = replace(still, opening=_held_opening(still, faces.opening))
    if still.opening is None:
        still = replace(still, thing=faces.thing)
    window, fills = still.best_crop()
    if fills:
        params = _move(still, window, film, fps=fps, duration=duration)
        return StillFraming(window, params, fills=True)
    # Every curve of the app's moves from the first frame to the last; which one is the photo's own.
    curve = random.Random(f"{seed_key}|easing").choice(EASINGS)
    base = KenBurnsParams(1.0, _IN_PLACE_WHOLE, _CENTRE, _CENTRE, fps, duration, curve)
    return StillFraming(window, _around(still, window, base))


def _held_opening(still: _Picture, opening: FaceBox | None) -> FaceBox | None:
    """The opening, where a full screen can hold all of it during the move: a part of one isn't
    gone through, and then the photo is like any other."""
    if opening is None or still.main:
        return None
    width, height = faces_extent([opening])
    across, down = min(1.0, 1 / still.shape), min(1.0, still.shape)
    if width * _LEAST_ZOOM > across or height * _LEAST_ZOOM > down:
        return None
    return replace(opening, outline=(opening.x1, opening.y1, opening.x2, opening.y2))


@dataclass(frozen=True, slots=True)
class _Person:
    """Somebody along the side that is cropped: their face and all of their head, what losing them
    costs, and how far they reach where that is known. A thing has no face, and its head is all of
    it."""

    face: tuple[float, float] | None
    head: tuple[float, float]
    weight: float
    reach: tuple[float, float] | None = None


def _reaches(person: _Person) -> float:
    """How far a person goes along the side that is cropped."""
    if person.face is None:
        return 0.0
    head = (person.face[1] - person.face[0]) * _ACROSS
    return max(head, person.reach[1] - person.reach[0]) if person.reach else head


def _side(face: FaceBox, across: bool) -> tuple[float, float]:
    return (face.x1, face.x2) if across else (face.y1, face.y2)


def _along(
    box: tuple[float, float, float, float] | None, across: bool
) -> tuple[float, float] | None:
    if box is None:
        return None
    return (box[0], box[2]) if across else (box[1], box[3])


def _cost(
    people: Sequence[_Person],
    around: Sequence[float],
    starts: np.ndarray,
    share: float,
    filling: float,
    *,
    across: bool,
    nobody: float,
    to_the_waist: bool = False,
) -> np.ndarray:
    """What crops of ``share`` that start at ``starts`` pay, ``filling`` being a full screen.

    ``nobody`` is where the middle of a photo without people goes.
    """
    aim = _weighted_middle(
        [(person.face or person.head, person.weight) for person in people], nobody
    )
    if any(person.face for person in people) and not across:
        aim += _HEADROOM * share
    cost = _OFF_CENTRE * np.abs(starts + share / 2 - aim) + 1 - filling / share
    if share > filling + _EPS:
        cost = cost + _ANY_BAND
    cost = cost + _SURROUNDINGS * _surroundings_lost(around, starts, share) ** _DEARER
    for person in people:
        lost = _part_outside(person.head, starts, share)
        if person.reach is not None:
            lost = lost + _part_outside(person.reach, starts, share)
        if person.face is not None:
            low, high = person.face
            # What the photo itself cuts off was never there to lose.
            if to_the_waist:
                crown = person.head[0]
                body = crown, min(1.0, crown + min(filling, _TO_THE_WAIST * (high - low)))
                lost = lost + _part_outside(body, starts, share) ** _DEARER
            else:
                reach, middle = _shoulders(low, high, filling), (low + high) / 2
                shoulders = max(0.0, middle - reach), min(1.0, middle + reach)
                lost = lost + _part_outside(shoulders, starts, share)
            cost = cost + _NEVER * _part_outside(person.face, starts, share)
        cost = cost + _SOMEBODY * person.weight * lost
    return cost


def _surroundings_lost(around: Sequence[float], starts: np.ndarray, share: float) -> np.ndarray:
    """The part of what there is to see that is past the edges of start..start + share."""
    before = np.concatenate([[0.0], np.cumsum(around)])
    places = np.linspace(0.0, 1.0, len(before))
    kept = np.interp(starts + share, places, before) - np.interp(starts, places, before)
    return np.clip(1 - kept / before[-1], 0.0, 1.0)


def _counted(weight: float) -> float:
    """What a head adds to the cost: how far it is above one that isn't worth any band.

    WHY not the weight itself: three riders far behind, not worth a band each, added up to one
    and made the rider in front small.
    """
    return max(0.0, weight - _COUNTS) / (1 - _COUNTS)


def _weighted_middle(heads: Sequence[tuple[tuple[float, float], float]], nobody: float) -> float:
    total = sum(weight for _, weight in heads)
    if not total:
        return nobody
    return sum(weight * (low + high) / 2 for (low, high), weight in heads) / total


def _shoulders(low: float, high: float, screen: float) -> float:
    """How far head and shoulders reach to each side of the middle of a head."""
    return max(high - low, min((high - low) * _ACROSS, screen * _OF_A_SCREEN)) / 2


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
    # A thing stands still: the photo drifts as it does with nobody in it, as long as that keeps it.
    shown = _inside(still.main, window)[:1]
    one = () if still.thing in still.main else shown
    planned = planned_move(
        still.seed_key,
        PictureFaces(one),
        film if film is FilmSubject.OTHER and not still.opening else FilmSubject.PERSON,
        fps=fps,
        duration=duration,
        portrait=window.height * still.size[1] > window.width * still.size[0],
    )
    paced = min(1.0, max(_LEAST_TRAVEL, duration / _FULL_TRAVEL_SECONDS))
    shorter = _part_of(planned, paced)
    if one:
        return _around(still, window, shorter)
    if all(_holds(shorter, at, shown) for at in (0.0, 1.0)):
        return shorter
    closest = max(shorter.zoom_start, shorter.zoom_end)
    return _around(still, window, replace(shorter, zoom_start=1.0, zoom_end=closest))


def _holds(params: KenBurnsParams, at: float, boxes: Sequence[FaceBox]) -> bool:
    """Whether the view at this share of the move has all of these in it."""
    x, y, size = crop_window(params, at)
    view = CropWindow(x - size / 2, y - size / 2, size, size)
    return all(view.holds(box) for box in boxes)


def _part_of(params: KenBurnsParams, part: float) -> KenBurnsParams:
    """The same zoom, going only part of its way."""
    start, end = params.zoom_start, params.zoom_end
    if end > start:
        return replace(params, zoom_end=start * (end / start) ** part)
    return replace(params, zoom_start=end * (start / end) ** part)


def _around(still: _Picture, window: CropWindow, params: KenBurnsParams) -> KenBurnsParams:
    """This zoom towards whoever the crop is for, no closer than holds them."""
    faces, heads = _inside(still.main, window), _inside(still.heads, window)
    kept = _inside(
        [_kept(*both, window) for both in zip(still.main, still.heads, strict=True)], window
    )
    # Somebody from edge to edge leaves no room, but a photo never stands still: then their outer
    # edge gives a little, their crown after it, and a face only where it fills the crop itself.
    least = max(_LEAST_ZOOM, min(_IN_PLACE, _closest(faces)))
    zoom = min(max(least, _closest(kept)), max(params.zoom_start, params.zoom_end))
    size = 1 / zoom
    if still.opening is not None:
        # The camera goes in later: until then the photo stays on its middle, as long as all of the
        # opening shows.
        aim = _held((kept, heads, faces), _CENTRE, size)
    else:
        aim = _aim(
            (kept, heads, faces), size, known=any(face.outline is not None for face in still.main)
        )
    aim = pan_for_centre(aim, size)
    if params.zoom_end > params.zoom_start:
        return replace(params, zoom_end=zoom, pan_start=_CENTRE, pan_end=aim)
    return replace(params, zoom_start=zoom, pan_start=aim, pan_end=_CENTRE)


def _closest(boxes: Sequence[FaceBox]) -> float:
    """The closest zoom that still holds all of these."""
    return 1 / max(faces_extent(boxes)) if boxes else math.inf


def _aim(held: Sequence[Sequence[FaceBox]], size: float, *, known: bool) -> tuple[float, float]:
    """The middle of a view of ``size`` on these people: it holds what is kept of them,
    before that their heads, and their faces before anything else.

    Of somebody whose outline isn't known that is the head and shoulders, and the rest of them is
    somewhere below: the view goes as far down as it can.
    """
    kept = held[0]
    if not kept:
        return _CENTRE
    left, right = min(box.x1 for box in kept), max(box.x2 for box in kept)
    top, bottom = min(box.y1 for box in kept), max(box.y2 for box in kept)
    return _held(held, ((left + right) / 2, (top + (bottom if known else 1.0)) / 2), size)


def _held(
    held: Sequence[Sequence[FaceBox]], middle: tuple[float, float], size: float
) -> tuple[float, float]:
    """The middle nearest this one of a view of ``size`` that holds these people, the last of ``held`` first."""
    x, y = middle
    for boxes in held:
        x = _holding([(box.x1, box.x2) for box in boxes], x, size)
        y = _holding([(box.y1, box.y2) for box in boxes], y, size)
    return x, y


def _holding(spans: Sequence[tuple[float, float]], middle: float, size: float) -> float:
    """The middle nearest this one of a view that holds all the spans; what doesn't fit loses the
    same on both sides."""
    first = max(high for _, high in spans) - size / 2
    last = min(low for low, _ in spans) + size / 2
    return (first + last) / 2 if first > last else min(last, max(first, middle))


def _kept(face: FaceBox, head: FaceBox, window: CropWindow) -> FaceBox:
    """What the move keeps of somebody: them with what they are on, or head and shoulders."""
    if face.outline is not None:
        left, top, right, bottom = face.outline
        return replace(face, x1=left, y1=min(top, head.y1), x2=right, y2=bottom)
    spans = []
    for low, high, whole in ((face.x1, face.x2, window.width), (face.y1, face.y2, window.height)):
        reach = max((high - low) / 2, _KEPT * _shoulders(low, high, whole))
        spans.append(((low + high) / 2 - reach, (low + high) / 2 + reach))
    (left, right), (top, bottom) = spans
    return replace(face, x1=left, y1=min(top, head.y1), x2=right, y2=bottom)


def _inside(faces: Sequence[FaceBox], window: CropWindow) -> tuple[FaceBox, ...]:
    return tuple(box for box in (window.within(face) for face in faces) if box.area > 0)
