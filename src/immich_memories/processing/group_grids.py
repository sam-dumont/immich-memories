"""The kinds of groups there are, and how many pictures each can show.

A wall and a mosaic are even grids, so they show a number that fills one: no place is ever empty.
Which grids there are follows the film's shape (its `frame`) and the shape of the places (`cells`):
a wide film has some whose places suit upright pictures. The other kinds have a place for each
picture there is, between a least and a most.
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = [
    "BURST",
    "CELLS",
    "CAROUSEL",
    "CLOUD",
    "Grid",
    "INSET",
    "INSET_BURST",
    "KINDS",
    "LARGE",
    "MOSAIC",
    "ONE_PERSON",
    "SPLIT",
    "SQUARE",
    "STACK",
    "STILLS",
    "UPRIGHT",
    "WALL",
    "WIDE",
    "frame_of",
    "grids",
    "least_shown",
    "most_shown",
    "whole_grid",
]

WALL = "wall"
MOSAIC = "mosaic"
CAROUSEL = "carousel"
STACK = "stack"
CLOUD = "cloud"
LARGE = "large_and_small"
ONE_PERSON = "one_person"
STILLS = "quick_stills"
BURST = "burst"
INSET = "inset_run"
INSET_BURST = "inset_burst"
SPLIT = "split"

# The shapes of a film, and of the places of a grid.
UPRIGHT = "upright"
WIDE = "wide"
SQUARE = "square"


# On a planned group: the shape of a grid's places. An upright film's have only one, and don't say so.
CELLS = "cells"


@dataclass(frozen=True, slots=True)
class Grid:
    """Columns and rows. The film's own photo takes `span` places side by side: in a wide film with
    upright places, it is the one wide picture."""

    columns: int
    rows: int
    span: int = 1

    @property
    def pictures(self) -> int:
        return self.columns * self.rows - self.span + 1


# By kind, frame and cells. The first grid of each on an upright film, and of a wide or square one
# where `many_pictures` plans none so small, is only for a planned group that lost pictures.
_GRIDS: dict[tuple[str, str, str], tuple[Grid, ...]] = {
    (WALL, UPRIGHT, UPRIGHT): (Grid(3, 3), Grid(3, 4), Grid(4, 4), Grid(4, 5)),
    (MOSAIC, UPRIGHT, UPRIGHT): (Grid(3, 2), Grid(3, 3), Grid(3, 4)),
    (WALL, WIDE, WIDE): (Grid(3, 3), Grid(4, 3), Grid(4, 4), Grid(5, 4)),
    (WALL, WIDE, UPRIGHT): (Grid(5, 2, 2), Grid(6, 3, 2), Grid(7, 3, 2)),
    (MOSAIC, WIDE, WIDE): (Grid(3, 3), Grid(4, 4)),
    (MOSAIC, WIDE, UPRIGHT): (Grid(4, 2), Grid(5, 3), Grid(6, 3)),
    (WALL, SQUARE, WIDE): (Grid(3, 3), Grid(3, 4), Grid(4, 4), Grid(4, 5)),
    (WALL, SQUARE, UPRIGHT): (Grid(3, 3), Grid(4, 3), Grid(4, 4), Grid(5, 4)),
    (MOSAIC, SQUARE, WIDE): (Grid(3, 3), Grid(3, 4)),
    (MOSAIC, SQUARE, UPRIGHT): (Grid(3, 3), Grid(4, 3)),
}
_IN_GRIDS = (WALL, MOSAIC)
# The fewest and the most of the others, the group's photo included. The fewest is again for one
# that lost pictures.
_PLACES: dict[str, tuple[int, int]] = {
    CAROUSEL: (4, 8),
    STACK: (5, 7),
    CLOUD: (5, 10),
    LARGE: (3, 5),
    ONE_PERSON: (3, 7),
    STILLS: (3, 6),  # Only a return to one place plans a sixth picture.
    BURST: (4, 6),
    INSET: (2, 5),
    INSET_BURST: (4, 7),
    SPLIT: (2, 2),
}
KINDS = (*_IN_GRIDS, *_PLACES)


def frame_of(canvas: tuple[float, float]) -> str:
    """The shape of a film of this size."""
    if canvas[0] == canvas[1]:
        return SQUARE
    return WIDE if canvas[0] > canvas[1] else UPRIGHT


def grids(kind: str, frame: str = UPRIGHT, cells: str = UPRIGHT) -> tuple[Grid, ...]:
    """The grids of this kind, the smallest first; none for a kind that isn't one."""
    return _GRIDS.get((kind, frame, cells), ())


def whole_grid(kind: str, pictures: int, frame: str = UPRIGHT, cells: str = UPRIGHT) -> Grid | None:
    """The largest grid of this kind that so many pictures fill; None for too few."""
    fits = [grid for grid in grids(kind, frame, cells) if grid.pictures <= pictures]
    return fits[-1] if fits else None


def most_shown(kind: str, pictures: int, frame: str = UPRIGHT, cells: str = UPRIGHT) -> int | None:
    """How many of so many pictures a group of this kind shows; None when they are too few."""
    if kind in _IN_GRIDS:
        grid = whole_grid(kind, pictures, frame, cells)
        return None if grid is None else grid.pictures
    least, most = _PLACES[kind]
    return min(most, pictures) if pictures >= least else None


def least_shown(kind: str, frame: str = UPRIGHT, cells: str = UPRIGHT) -> int:
    """The fewest pictures a group of this kind is ever drawn with."""
    if kind in _IN_GRIDS:
        return grids(kind, frame, cells)[0].pictures
    return _PLACES[kind][0]
