"""One photo gives half its screen to its partner, then takes it back."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace

from immich_memories.processing.group_curves import Move, between
from immich_memories.processing.group_scene import (
    Crop,
    FacesCut,
    Ground,
    GroupMoments,
    MainPicture,
    Moment,
    NoPlace,
    Place,
    Pose,
    Scene,
    ScenePicture,
    crops_to,
    placed,
)


@dataclass(frozen=True, slots=True)
class _Split:
    photo: Pose
    pair: tuple[Pose, Pose]
    enter: Move
    leave: Move
    grounds: tuple[Ground, ...] = (Ground(),)

    @property
    def places(self) -> tuple[Place, ...]:
        return placed(self.pair)

    @property
    def alone(self) -> tuple[float, float]:
        return 0.0, self.enter.start

    @property
    def stands(self) -> tuple[float, float]:
        return self.enter.end, self.leave.start

    def at(self, t: float) -> Moment:
        step = self.enter.at(t) - self.leave.at(t)
        if step <= 0:
            return Moment((self.photo,))
        if step >= 1:
            return Moment(self.pair)
        first, second = self.pair
        photo = self.photo
        width = between(photo.width, first.width, step)
        # Interpolate source pixels at the two scales so the moving edge never stretches a face.
        scale = between(photo.width / photo.crop.width, first.width / first.crop.width, step)
        crop = photo.crop.towards(first.crop, step * first.width / first.crop.width / scale)
        main = replace(
            photo,
            x=between(photo.x, first.x, step),
            y=between(photo.y, first.y, step),
            width=width,
            height=between(photo.height, first.height, step),
            crop=crop,
        )
        other = replace(
            second,
            x=second.x + (second.x - first.x) * (1 - step),
            y=second.y + (second.y - first.y) * (1 - step),
        )
        return Moment((main, other))


def _check(picture: ScenePicture, crop: Crop, index: int) -> None:
    # Even a smaller face beside the subject must fit. A subject without faces can be too wide.
    for box in (*picture.faces, picture.thing):
        if box and crop.within(box).area * crop.width * crop.height < box.area - 1e-6:
            raise FacesCut([index])


def split(
    canvas: tuple[float, float],
    pictures: Sequence[ScenePicture],
    moments: GroupMoments,
    look: dict[str, int],
    photo: MainPicture,
) -> Scene:
    """Slide in from either end of the long side, keeping the two pictures flush."""
    width, height = canvas
    wrong = [i for i, p in enumerate(pictures) if (width - height) * (p.aspect - 1) >= 0]
    if wrong:
        raise NoPlace(wrong)
    wide = width > height
    w, h = (width / 2, height) if wide else (width, height / 2)
    first, second = crops_to(pictures, (w / h, w / h))
    (alone,) = crops_to(pictures[:1], (width / height,))
    _check(pictures[0], alone, 0)
    _check(pictures[0], first, 0)
    _check(pictures[1], second, 1)
    side = 1 if look["seed"] % 2 else -1
    dx, dy = side * (width - w) / 2, side * (height - h) / 2
    whole = replace(photo.whole, width=width, height=height, crop=alone)
    pair = (
        Pose(0, whole.x - dx, whole.y - dy, w, h, 0, 1, first),
        Pose(1, whole.x + dx, whole.y + dy, w, h, 0, 1, second),
    )
    (starts,) = moments.beats
    ends = moments.alone_at
    if ends is None or ends <= starts:
        raise ValueError("A pair needs time to come together and part")
    beat = (ends - starts) / 6
    return _Split(whole, pair, Move(starts, starts + beat), Move(ends - beat, ends))
