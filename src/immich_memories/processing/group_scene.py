"""What every layout of several pictures is made of: pictures, the part of each that shows, and
where each one is in a frame.

A layout (`group_wall`, `group_carousel` and the others) says where its pictures are at any moment, as a `Scene`.
`group_frames` draws whatever a scene says, so another layout needs a scene of its own and no
drawing.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from itertools import starmap
from typing import Protocol

from immich_memories.analysis.facts.framing_target import framing_centre
from immich_memories.analysis.facts.subject_framing import FaceBox
from immich_memories.photos.ken_burns_moves import whole_head

__all__ = [
    "Crop",
    "FacesCut",
    "NoPlace",
    "TooSmall",
    "LEAST_SEEN_CUT",
    "MOST_ENLARGED",
    "Ground",
    "GroupMoments",
    "MainPicture",
    "Moment",
    "Place",
    "Pose",
    "ScenePicture",
    "Scene",
    "Shadow",
    "crop_to",
    "crop_to_head",
    "crops_to",
    "enlarged",
    "full_screen",
    "holds",
    "main_faces",
    "placed",
    "turned",
]

# Faces much smaller than the largest one are passers-by: a crop needn't keep them.
_MAIN_FACE = 0.4
# Room kept around a face, across and down, in shares of it; less when that fits nowhere.
_AIRS = ((0.22, 0.30), (0.10, 0.10), (0.0, 0.0))
# Faces stand a little above the middle of what shows, by this share of it.
_ABOVE = 0.08
# A photo whose shape is within this of the screen's fills it when only air is lost.
_THIN_BANDS = 0.645 / 0.5625
_EPS = 1e-6
# How long a photo's whole move takes at the least: about as long as the film shows one.
_A_STILL = 4.0
# A face may lose this share of its box: less than anyone sees.
LEAST_SEEN_CUT = 0.04
# A picture is never shown at more than twice its own size.
MOST_ENLARGED = 2.0


class NoPlace(ValueError):
    """These pictures, by their place in the group, can't be shown in it, and `why`."""

    why = "has no place"

    def __init__(self, indices: Sequence[int]) -> None:
        super().__init__(f"Some of the group's pictures can't be shown: each {self.why}")
        self.indices = tuple(indices)


class FacesCut(NoPlace):
    """These have a face that no place shows whole."""

    why = "has faces that fit in no place"


class TooSmall(NoPlace):
    """These would be seen larger than their pixels allow."""

    why = "is too small for its place"


@dataclass(frozen=True, slots=True)
class ScenePicture:
    """What placing a picture needs of it: width over height, its faces, the memory's people, and
    its asset (`key`), from which it has its own way of moving."""

    aspect: float
    faces: tuple[FaceBox, ...] = ()
    subjects: frozenset[str] = frozenset()
    key: str = ""
    # How many pixels wide it is, in those the layout counts in.
    pixels: float = math.inf
    # What it was taken of, with nobody on it.
    thing: FaceBox | None = None
    # The film's look while the picture has the screen to itself. Tiles keep their own framing.
    scale_mode: str | None = None


@dataclass(frozen=True, slots=True)
class Crop:
    """The part of a picture that shows, in shares of it, by its centre."""

    x: float = 0.5
    y: float = 0.5
    width: float = 1.0
    height: float = 1.0

    def within(self, face: FaceBox) -> FaceBox:
        """The face in shares of what shows, the part of it that does; without area when none."""
        x1, x2 = ((x - self.x) / self.width + 0.5 for x in (face.x1, face.x2))
        y1, y2 = ((y - self.y) / self.height + 0.5 for y in (face.y1, face.y2))
        return replace(
            face,
            x1=min(1.0, max(0.0, x1)),
            y1=min(1.0, max(0.0, y1)),
            x2=min(1.0, max(0.0, x2)),
            y2=min(1.0, max(0.0, y2)),
        )

    def part(self, of_it: Crop) -> Crop:
        """This part of what shows."""
        return Crop(
            self.x + (of_it.x - 0.5) * self.width,
            self.y + (of_it.y - 0.5) * self.height,
            self.width * of_it.width,
            self.height * of_it.height,
        )

    def towards(self, other: Crop, way: float) -> Crop:
        """This far (0 to 1) on the way to showing another part."""
        return Crop(
            self.x + (other.x - self.x) * way,
            self.y + (other.y - self.y) * way,
            self.width + (other.width - self.width) * way,
            self.height + (other.height - self.height) * way,
        )


def _evenly(x: float) -> float:
    return x


@dataclass(frozen=True, slots=True)
class MainPicture:
    """The group's own photo: which picture, its asset (`key`), and how it fills the screen.

    `moves` is the slow move the film gives it on a screen of its own: what shows of the part it
    has there, at its start and at its end, and `eases` how it goes from one to the other. It moves
    from the first frame to the last of its time.
    """

    index: int
    key: str
    canvas: tuple[float, float]
    width: float
    height: float
    crop: Crop = Crop()
    moves: tuple[Crop, Crop] = (Crop(), Crop())
    eases: Callable[[float], float] = _evenly

    @property
    def fills(self) -> bool:
        return (self.width, self.height) == self.canvas

    @property
    def from_whole(self) -> MainPicture:
        """The same with a move that starts on all that shows: for a photo that lands there."""
        nearest = min(self.moves[::-1], key=lambda crop: crop.width)
        return replace(self, moves=(Crop(), nearest))

    def moved(self, t: float, lasts: float) -> Crop:
        """What shows of its part after so many seconds of a move of this length. A short one goes
        at the pace of any photo of the film, and doesn't get to its end."""
        way = self.eases(min(1.0, max(0.0, t / max(_A_STILL, lasts))))
        start, end = self.moves
        size = start.width * (end.width / start.width) ** way
        far = end.width - start.width
        # As the film's own moves: the middle goes as far as the size does.
        step = way if abs(far) < 1e-12 else (size - start.width) / far
        return start.towards(end, step)

    def also(self, crop: Crop, moved: Crop) -> Crop:
        """What shows of another part of the picture, lying exactly over this one, once this one
        shows so much of itself."""
        mine = self.crop
        return Crop(
            mine.x + (moved.x - 0.5) * mine.width + (crop.x - mine.x) * moved.width,
            mine.y + (moved.y - 0.5) * mine.height + (crop.y - mine.y) * moved.height,
            crop.width * moved.width,
            crop.height * moved.height,
        )

    def zooming(self, by: float, lasts: float, *, out: bool) -> MainPicture:
        """The same with a slow zoom of its own, by this much in a time of this length: in from all
        that shows, or out to it."""
        rate = by ** (max(_A_STILL, lasts) / lasts)
        start, end = (1 / by, rate / by) if out else (1.0, 1 / rate)
        moves = Crop(width=start, height=start), Crop(width=end, height=end)
        return replace(self, moves=moves, eases=_evenly)

    @property
    def whole(self) -> Pose:
        """All that ever shows of it on the screen."""
        x, y = self.canvas[0] / 2, self.canvas[1] / 2
        return Pose(self.index, x, y, self.width, self.height, 0.0, 1.0, self.crop)

    def alone(self, t: float, lasts: float) -> Pose:
        """It alone on the screen, after so many seconds of its move."""
        return replace(self.whole, crop=self.crop.part(self.moved(t, lasts)))


@dataclass(frozen=True, slots=True)
class GroupMoments:
    """Seconds from the first frame: the beats on which pictures come in, in order, and the one on
    which the group's photo has the screen to itself again, or starts to, None when it doesn't.
    `photo_at` is when the photo takes its place among the others."""

    beats: tuple[float, ...]
    alone_at: float | None
    seconds: float
    photo_at: float = 0.0


@dataclass(frozen=True, slots=True)
class Shadow:
    """A soft shadow: how far it lies from its picture and how soft it is in pixels, how dark."""

    x: float
    y: float
    blur: float
    dark: float = 0.3


@dataclass(frozen=True, slots=True)
class Pose:
    """One picture in one frame: its centre and size in pixels, its lean, how much of it is there
    (0 to 1), the part it shows, how round its corners are in pixels, and its shadow.

    `border` is the width of its white edge, inside its size, and `framed` how much of that edge is
    there. `light` below 1 darkens it.
    """

    index: int
    x: float
    y: float
    width: float
    height: float
    angle: float
    presence: float
    crop: Crop
    radius: float = 0.0
    shadow: Shadow | None = None
    border: float = 0.0
    framed: float = 1.0
    light: float = 1.0

    def under(self, crop: Crop) -> tuple[float, float, float]:
        """Where this part of the picture lies exactly over it as it is here: the part's centre and
        its width."""
        width, height = self.width / self.crop.width, self.height / self.crop.height
        x = self.x + (crop.x - self.crop.x) * width
        y = self.y + (crop.y - self.crop.y) * height
        return x, y, crop.width * width


@dataclass(frozen=True, slots=True)
class Ground:
    """A background: the blur of a picture, or only of the part it shows full screen."""

    index: int = 0
    shown: bool = False


@dataclass(frozen=True, slots=True)
class Moment:
    """One frame: the pictures from the back to the front.

    `veil` is how much of the group's photo's own background lies over all but the last of them.
    `alone` is how much of the `photo` on a screen of its own lies over everything.
    `ground` is where the background is among the scene's `grounds`: 1.5 is half the second and
    half the third. `light` below 1 darkens it.
    """

    poses: tuple[Pose, ...]
    veil: float = 0.0
    alone: float = 0.0
    photo: Pose | None = None
    ground: float = 0.0
    light: float = 1.0


@dataclass(frozen=True, slots=True)
class Place:
    """Where a picture rests, its size there, and the part of it that shows."""

    x: float
    y: float
    width: float
    height: float
    crop: Crop


class Scene(Protocol):
    """A layout in motion. `places` are in the pictures' order."""

    @property
    def grounds(self) -> tuple[Ground, ...]: ...

    @property
    def places(self) -> tuple[Place, ...]: ...

    @property
    def stands(self) -> tuple[float, float]:
        """From when to when every picture is there and nothing moves."""
        ...

    @property
    def alone(self) -> tuple[float, float]:
        """From when to when the group's photo has the screen to itself."""
        ...

    def at(self, t: float) -> Moment:
        """Everything on screen at `t` seconds."""
        ...


@dataclass(frozen=True, slots=True)
class _Enlarged:
    """A scene made for a smaller screen of the same shape."""

    scene: Scene
    by: float

    @property
    def grounds(self) -> tuple[Ground, ...]:
        return self.scene.grounds

    @property
    def places(self) -> tuple[Place, ...]:
        return tuple(
            Place(
                row.x * self.by,
                row.y * self.by,
                row.width * self.by,
                row.height * self.by,
                row.crop,
            )
            for row in self.scene.places
        )

    @property
    def stands(self) -> tuple[float, float]:
        return self.scene.stands

    @property
    def alone(self) -> tuple[float, float]:
        return self.scene.alone

    def at(self, t: float) -> Moment:
        moment = self.scene.at(t)
        photo = moment.photo and self._pose(moment.photo)
        return replace(moment, poses=tuple(map(self._pose, moment.poses)), photo=photo)

    def _pose(self, pose: Pose) -> Pose:
        by, shadow = self.by, pose.shadow
        return replace(
            pose,
            x=pose.x * by,
            y=pose.y * by,
            width=pose.width * by,
            height=pose.height * by,
            radius=pose.radius * by,
            border=pose.border * by,
            shadow=shadow
            and replace(shadow, x=shadow.x * by, y=shadow.y * by, blur=shadow.blur * by),
        )


def placed(poses: Sequence[Pose]) -> tuple[Place, ...]:
    """Where these pictures are, in the pictures' order."""
    rows = sorted(poses, key=lambda pose: pose.index)
    return tuple(Place(row.x, row.y, row.width, row.height, row.crop) for row in rows)


def crops_to(pictures: Sequence[ScenePicture], shapes: Sequence[float]) -> list[Crop]:
    """The part of each picture that shows in its own shape. Raises `FacesCut` for those whose
    faces it would cut."""
    found = list(starmap(crop_to, zip(pictures, shapes, strict=True)))
    if cut := [index for index, crop in enumerate(found) if crop is None]:
        raise FacesCut(cut)
    return [crop for crop in found if crop is not None]


def enlarged(scene: Scene, by: float) -> Scene:
    """The same scene on a screen this many times as large: a layout can count in the pixels of
    one size."""
    return _Enlarged(scene, by)


def main_faces(picture: ScenePicture) -> list[FaceBox]:
    """The faces that count, the part of each that is in the picture."""
    faces = [_with_room(face, 0, 0) for face in picture.faces]
    tallest = max((face.y2 - face.y1 for face in faces), default=0.0)
    return [face for face in faces if face.area > 0 and face.y2 - face.y1 > _MAIN_FACE * tallest]


def crop_to(picture: ScenePicture, aspect: float, *, roomy: bool = False) -> Crop | None:
    """The largest part of the picture of this shape with every main face in it, or None. With
    `roomy`, only one that keeps the air around the faces too. With nobody on it, the part around
    what it was taken of."""
    share = (min(1.0, aspect / picture.aspect), min(1.0, picture.aspect / aspect))
    faces = main_faces(picture)
    if not faces:
        thing = picture.thing or FaceBox(0.0, 0.0, 1.0, 1.0, named=False)
        middle = (thing.x1 + thing.x2) / 2, (thing.y1 + thing.y2) / 2
        return Crop(_inside(middle[0], share[0]), _inside(middle[1], share[1]), *share)
    for air in _AIRS[:1] if roomy else _AIRS:
        aired = [_with_room(face, *air) for face in faces]
        x1, x2 = min(face.x1 for face in aired), max(face.x2 for face in aired)
        y1, y2 = min(face.y1 for face in aired), max(face.y2 for face in aired)
        if roomy and (x2 - x1 > share[0] + _EPS or y2 - y1 > share[1] + _EPS):
            return None
        toward = ((x1 + x2) / 2, (y1 + y2) / 2 + _ABOVE * share[1])
        x, y = framing_centre(aired, picture.subjects, share, toward=toward)
        crop = Crop(_inside(x, share[0]), _inside(y, share[1]), *share)
        if all(holds(crop, face) for face in faces):
            return crop
    return None


def crop_to_head(picture: ScenePicture, head: FaceBox, aspect: float, across: float) -> Crop | None:
    """The part of this shape nearest to one head, with a little room around all of it, for a place
    this many pixels wide. A small head is seen from further off, before it gets larger than its
    pixels allow.

    Where that would cut somebody beside them, it is the largest part with everybody's face.
    """
    largest = min(1.0, aspect / picture.aspect)
    whole = whole_head(head)
    room = _with_room(whole, *_AIRS[1])
    down_for_across = picture.aspect / aspect
    needed = max(room.x2 - room.x1, (room.y2 - room.y1) / down_for_across)
    share = min(largest, max(needed, across / MOST_ENLARGED / picture.pixels))
    shares = share, share * down_for_across
    # Their face a little above the middle, as in every crop, and lower where the head needs it.
    middle = (head.y1 + head.y2) / 2 + _ABOVE * shares[1]
    middle = max(room.y2 - shares[1] / 2, min(middle, room.y1 + shares[1] / 2))
    crop = Crop(_inside((room.x1 + room.x2) / 2, shares[0]), _inside(middle, shares[1]), *shares)
    others = [face for face in main_faces(picture) if not _same(face, head)]
    if holds(crop, whole) and not any(_cuts(crop, face) for face in others):
        return crop
    return crop_to(picture, aspect)


def full_screen(
    index: int, key: str, picture: ScenePicture, canvas: tuple[float, float]
) -> MainPicture:
    """The photo filling the screen where that cuts no face, else as much of it as its faces
    need, over its own blur. Thin bands look like a mistake: they go when only air is lost."""
    if picture.scale_mode in {"fit", "blur"}:
        width = min(canvas[0], canvas[1] * picture.aspect)
        return MainPicture(index, key, canvas, width, width / picture.aspect)
    screen = canvas[0] / canvas[1]
    crop = crop_to(picture, screen, roomy=True)
    if crop is not None:
        return MainPicture(index, key, canvas, *canvas, crop)
    # From a little wider than the screen to the whole picture: the first that keeps the faces.
    step = 0.05 if picture.aspect > screen else -0.05
    shapes = [screen + step * (n + 1.15) for n in range(40)]
    shapes = [shape for shape in shapes if shape > 0 and (picture.aspect - shape) * step > 0]
    views = ((shape, crop_to(picture, shape, roomy=True)) for shape in shapes)
    shape, crop = next(((s, c) for s, c in views if c is not None), (picture.aspect, Crop()))
    if max(shape / screen, screen / shape) <= _THIN_BANDS:
        whole = crop_to(picture, screen)
        if whole is not None:
            return MainPicture(index, key, canvas, *canvas, whole)
    width = min(canvas[0], canvas[1] * shape)
    return MainPicture(index, key, canvas, width, width / shape, crop)


def holds(crop: Crop, face: FaceBox) -> bool:
    """Whether the face is all there but for a sliver nobody sees."""
    x1, x2 = crop.x - crop.width / 2, crop.x + crop.width / 2
    y1, y2 = crop.y - crop.height / 2, crop.y + crop.height / 2
    across = max(0.0, min(x2, face.x2) - max(x1, face.x1))
    down = max(0.0, min(y2, face.y2) - max(y1, face.y1))
    return across * down >= (1 - LEAST_SEEN_CUT) * face.area


def _cuts(crop: Crop, face: FaceBox) -> bool:
    """Whether some of the face shows, and not all of it."""
    return crop.within(face).area > 0 and not holds(crop, face)


def _same(one: FaceBox, other: FaceBox) -> bool:
    """Whether two boxes are about the same head: the middle of one is in the other."""
    x, y = (one.x1 + one.x2) / 2, (one.y1 + one.y2) / 2
    return other.x1 < x < other.x2 and other.y1 < y < other.y2


def _with_room(face: FaceBox, across: float, down: float) -> FaceBox:
    dx, dy = (face.x2 - face.x1) * across, (face.y2 - face.y1) * down
    return replace(
        face,
        x1=max(0.0, face.x1 - dx),
        y1=max(0.0, face.y1 - dy),
        x2=min(1.0, face.x2 + dx),
        y2=min(1.0, face.y2 + dy),
    )


def _inside(centre: float, share: float) -> float:
    return min(1 - share / 2, max(share / 2, centre))


def turned(x: float, y: float, degrees: float) -> tuple[float, float]:
    """A point turned around the origin."""
    cos, sin = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    return x * cos - y * sin, x * sin + y * cos
