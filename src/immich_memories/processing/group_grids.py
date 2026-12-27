"""The even grids a group of pictures fills, by its kind and number: no place is ever empty."""

from __future__ import annotations

__all__ = ["GRIDS", "MOSAIC", "WALL", "whole_grid"]

WALL = "wall"
MOSAIC = "mosaic"

# Columns and rows on an upright film. The first grid of each is only for a planned group that
# lost pictures on the way: none is planned with so few.
GRIDS: dict[str, tuple[tuple[int, int], ...]] = {
    WALL: ((3, 3), (3, 4), (4, 4), (4, 5)),
    MOSAIC: ((3, 2), (3, 3), (3, 4)),
}


def whole_grid(kind: str, pictures: int) -> tuple[int, int] | None:
    """The largest grid of this kind that so many pictures fill; None for too few."""
    fits = [grid for grid in GRIDS[kind] if grid[0] * grid[1] <= pictures]
    return fits[-1] if fits else None
