"""One inset stays beside the photo. Its picture changes on the beat."""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass, replace

from immich_memories.processing.group_grids import INSET_BURST, most_shown
from immich_memories.processing.group_inset import inset_run
from immich_memories.processing.group_scene import (
    Ground,
    GroupMoments,
    MainPicture,
    Moment,
    Place,
    Scene,
    ScenePicture,
    crops_to,
)


@dataclass(frozen=True, slots=True)
class _InsetBurst:
    window: Scene
    changes: tuple[float, ...]
    places: tuple[Place, ...]

    @property
    def grounds(self) -> tuple[Ground, ...]:
        return self.window.grounds

    @property
    def alone(self) -> tuple[float, float]:
        return self.window.alone

    @property
    def stands(self) -> tuple[float, float]:
        return self.changes[-1], self.window.stands[1]

    def at(self, t: float) -> Moment:
        moment = self.window.at(t)
        if len(moment.poses) == 1:
            return moment
        photo, window = moment.poses
        index = 1 + bisect_right(self.changes, t)
        shown = replace(window, index=index, crop=self.places[index].crop)
        return replace(moment, poses=(photo, shown))


def inset_burst(
    canvas: tuple[float, float],
    pictures: Sequence[ScenePicture],
    moments: GroupMoments,
    look: dict[str, float],
    photo: MainPicture,
) -> Scene:
    """Place the first inset once, then crop every other picture to that same window."""
    count = len(pictures)
    if most_shown(INSET_BURST, count) != count or len(moments.beats) != count - 1:
        raise ValueError("An inset burst needs a beat for each of three to six pictures")
    window = inset_run(canvas, pictures[:2], replace(moments, beats=moments.beats[:1]), look, photo)
    main, inset = window.places
    shapes = [pictures[0].aspect, *([inset.width / inset.height] * (count - 1))]
    crops = crops_to(pictures, shapes)
    places = (main, *(replace(inset, crop=crop) for crop in crops[1:]))
    return _InsetBurst(window, moments.beats[1:], places)
