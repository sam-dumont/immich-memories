"""What each kind of group asks for on a film of each shape: how many pictures it is planned with,
how much it leans, and which of the film's photos and extra pictures it suits.

On an upright film every grid has upright places. On a wide or square one a wall or a mosaic comes
in two: with wide places and with upright ones, and the pictures there are decide.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from immich_memories.processing.group_grids import (
    CAROUSEL,
    CELLS,
    CLOUD,
    INSET,
    LARGE,
    MOSAIC,
    SQUARE,
    STILLS,
    UPRIGHT,
    WALL,
    WIDE,
    grids,
    least_shown,
)

__all__ = ["FEWEST", "Layout", "layouts", "shape_of_film"]


# The shape of a film, by its orientation, and of a picture, by its places' shape.
_FRAMES = {"portrait": UPRIGHT, "landscape": WIDE, "square": SQUARE}
_PICTURE = {UPRIGHT: "portrait", WIDE: "landscape"}

# Pictures in a planned group, its photo included. A smaller one is only drawn when pictures are
# lost on the way.
_COUNTS = {
    CLOUD: (9, 8, 7),
    CAROUSEL: (8, 7, 6, 5),
    STILLS: (5, 4),
    INSET: (5, 4, 3),
    LARGE: (5, 4),
}
# No group is planned with fewer.
FEWEST = min(min(counts) for counts in _COUNTS.values())
_IN_GRIDS = (WALL, MOSAIC)
# The smallest wall or mosaic planned: a smaller grid is only for one that lost pictures. A wide
# film's wall around one wide photo is full with nine.
_LEAST = {WALL: 12, MOSAIC: 8}
_LEAST_BESIDE_A_WIDE_ONE = 9

# How much each kind leans, in degrees; the others stand straight, or lean by themselves.
_LEANS = {MOSAIC: (6.0, 11.0), CLOUD: (2.5, 5.5), INSET: (2.5, 5.5), LARGE: (2.5, 5.5)}
# A mosaic covers all of a wide or square screen: the more it leans, the more of it is off screen.
_LEAN_OF_A_COVERING_MOSAIC = (2.5, 5.5)

# These open on their photo, or show every picture on the whole screen: they want the film's shape.
_LIKE_THE_FILM = {
    UPRIGHT: frozenset({WALL, CAROUSEL, STILLS}),
    WIDE: frozenset({WALL, STILLS}),
    SQUARE: frozenset[str](),
}
# This shows the others nearly as large as the screen: one of another shape would leave most of it
# empty.
_LARGE_CARDS = {UPRIGHT: frozenset({CAROUSEL})}


@dataclass(frozen=True, slots=True)
class Layout:
    """One kind of group on a film of one shape, with places of one shape where it is a grid."""

    kind: str
    frame: str = UPRIGHT
    cells: str = UPRIGHT

    @property
    def counts(self) -> tuple[int, ...]:
        """How many pictures it is planned with, the most first."""
        if self.kind not in _IN_GRIDS:
            return _COUNTS[self.kind]
        rows = grids(self.kind, self.frame, self.cells)
        least = _LEAST_BESIDE_A_WIDE_ONE if rows[0].span > 1 else _LEAST[self.kind]
        return tuple(row.pictures for row in reversed(rows) if row.pictures >= least)

    @property
    def lean(self) -> tuple[float, float] | None:
        if self.kind == MOSAIC and self.frame != UPRIGHT:
            return _LEAN_OF_A_COVERING_MOSAIC
        return _LEANS.get(self.kind)

    @property
    def options(self) -> dict[str, str]:
        """What its drawer has to know of it."""
        in_two_ways = self.kind in _IN_GRIDS and self.frame != UPRIGHT
        return {CELLS: self.cells} if in_two_ways else {}

    @property
    def fewest(self) -> int:
        """The smallest it is drawn with, when pictures are lost."""
        return least_shown(self.kind, self.frame, self.cells)

    @property
    def wants(self) -> str | None:
        """The shape the extra pictures should have, None where any does as well."""
        if self.kind in _LARGE_CARDS.get(self.frame, ()):
            return _PICTURE[self.frame]
        if self.kind in _IN_GRIDS and self.frame != UPRIGHT:
            return _PICTURE[self.cells]
        return None

    def shows(self, shape: str) -> bool:
        """Whether it has a place for an extra picture of this shape. A quick still fills the whole
        screen: one of another shape would lose more than half of itself there."""
        return self.kind != STILLS or shape == _PICTURE.get(self.frame)

    def takes(self, photo: str, others: Sequence[str], *, empty: bool) -> bool:
        """Whether a photo of this shape can be the group's own, with these others of the film.
        The pictures of an inset run lie over it, so it has to be `empty`: nobody on it."""
        if self.kind == INSET and not empty:
            return False
        if self.kind in _LIKE_THE_FILM[self.frame]:
            shape = _PICTURE[self.frame]
            # On a wall of a wide film only its own photo fills the screen.
            alone = self.kind == WALL and self.frame != UPRIGHT
            return photo == shape and (alone or all(other == shape for other in others))
        if self.kind == MOSAIC and self.frame != UPRIGHT:
            # It grows out of its place until it is as the film shows it.
            return photo == _PICTURE[self.cells]
        return True


def layouts(kind: str, frame: str) -> tuple[Layout, ...]:
    """The ways to show a group of this kind on a film of this shape, none where it doesn't suit it:
    no picture has the shape of a square film, and a square photo has little room beside faces."""
    if frame == SQUARE and kind in {STILLS, INSET}:
        return ()
    if kind in _IN_GRIDS and frame != UPRIGHT:
        return Layout(kind, frame, WIDE), Layout(kind, frame, UPRIGHT)
    return (Layout(kind, frame),)


def shape_of_film(orientation: str | None) -> str | None:
    """The shape of a film of this orientation, None when nobody knows."""
    return _FRAMES.get(orientation or "")
