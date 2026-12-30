"""The film's shared screens after an owner's edits: the ones selection decided, less those an
edit took apart.

A swapped picture takes the place of the one it replaces when it has the same shape. A shot whose
partner was removed, or swapped for a picture of another shape, has the screen to itself. Nothing
else changes: an edit to one shot never has the other screens of the film decided again.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping

from immich_memories.api.models import Asset, VideoClipInfo

__all__ = ["slots_after_edits", "stands_like"]

_Slot = tuple[str, ...]


def slots_after_edits(
    slots: Mapping[str, _Slot | None],
    swaps: Mapping[str, str],
    fits: Callable[[str, str], bool],
) -> dict[str, _Slot] | None:
    """The screen of every kept shot, by the picture that plays, in the pictures that play.

    `slots` are the kept shots of the cut with the screen selection gave each, `swaps` the picture
    that replaces a shot, and `fits` whether it can take its place. None for a cut whose screens
    selection never decided: the render still decides them.
    """
    if any(slot is None for slot in slots.values()):
        return None

    def stays(key: str) -> bool:
        return key in slots and (key not in swaps or fits(key, swaps[key]))

    after = {}
    for key, slot in slots.items():
        playing = swaps.get(key, key)
        whole = slot is not None and len(slot) > 1 and all(map(stays, slot))
        after[playing] = tuple(swaps.get(k, k) for k in slot or ()) if whole else (playing,)
    return after


def stands_like(first: VideoClipInfo | Asset, second: VideoClipInfo | Asset) -> bool:
    """Whether both are upright, or both wide. One of unknown size is neither."""
    return _upright(first) is not None and _upright(first) == _upright(second)


def _upright(picture: VideoClipInfo | Asset) -> bool | None:
    if isinstance(picture, VideoClipInfo):
        width, height = picture.displayed_width, picture.displayed_height
        if width and height:
            return None if width == height else picture.is_portrait
        picture = picture.asset
    if not picture.width or not picture.height or picture.width == picture.height:
        return None
    return picture.height > picture.width
