"""A group never blows a small picture up: past twice its own size it has no place there."""

import pytest

from immich_memories.processing.group_grids import STILLS
from immich_memories.processing.group_layouts import lay_out
from immich_memories.processing.group_scene import (
    GroupMoments,
    ScenePicture,
    TooSmall,
    full_screen,
)


@pytest.mark.parametrize("canvas", [(1080, 1920), (2160, 3840)])
def test_only_a_picture_seen_at_more_than_twice_its_size_has_no_place(canvas):
    def asked(*widths: int) -> list[ScenePicture]:
        return [ScenePicture(9 / 16, key=f"p{n}", pixels=wide) for n, wide in enumerate(widths)]

    def shown(pictures: list[ScenePicture]) -> None:
        moments = GroupMoments((1.0, 2.0, 3.0), None, 5.0)
        photo = full_screen(0, "p0", pictures[0], (1080, 1920))
        lay_out(STILLS, canvas, pictures, moments, {"seed": 3, "way": 1}, photo)

    enough, fewer = canvas[0] * 0.6, canvas[0] * 0.3
    shown(asked(enough, enough, enough, enough))
    with pytest.raises(TooSmall, match="too small") as refused:
        # The group's own photo is as large in any other film.
        shown(asked(fewer, enough, fewer, enough))
    assert refused.value.indices == (2,)
