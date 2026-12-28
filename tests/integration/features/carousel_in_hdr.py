"""What the films of groups whose pictures come one after the other are measured by, in HDR."""

from __future__ import annotations

from itertools import groupby

import numpy as np

from immich_memories.analysis.dynamic.many_pictures import SPARE
from immich_memories.processing.group_grids import CAROUSEL
from tests.integration.features.group_films import Film, _groups
from tests.integration.features.hdr_effects import (
    KINDS,
    SAME,
    _seconds,
)
from tests.integration.features.hdr_films import frame_at, light_of, plain_colours


def assert_the_cards_beside_the_middle_one_keep_their_light(hdr_film: Film, transfer: str) -> None:
    """An eighth of the values of ordinary video goes there, which leaves 74 % of the light."""
    colours = plain_colours(hdr_film("", transfer), KINDS[transfer])
    made = hdr_film(CAROUSEL, transfer)

    for unit in _groups(made):
        kinds = {
            KINDS[transfer][row.asset_id] for row in unit.pictures if not row.options.get(SPARE)
        }
        frames = [frame_at(made.film, second) for second in _seconds(made, unit)]
        stand = [
            (
                next((k for k in kinds & colours.keys() if _is(_middle(frame), colours[k])), None),
                frame,
            )
            for frame in frames
        ]
        # Halfway through the time each card has the middle, in turn: as it comes, it still covers
        # the edge its neighbour comes to.
        stays = [list(rows) for kind, rows in groupby(stand, key=lambda row: row[0]) if kind]
        cards = [rows[len(rows) // 2] for rows in stays]
        one_way, other_way = [], []
        for (before, _), (_, frame), (after, _) in zip(cards, cards[1:], cards[2:], strict=False):
            for left, right, found in ((before, after, one_way), (after, before, other_way)):
                found += [
                    _light(side, transfer) / _light(np.array(colours[kind]), transfer)
                    for side, kind in ((_edge(frame, 0), left), (_edge(frame, -1), right))
                ]
        print("beside the middle card", transfer, one_way, other_way)
        assert one_way
        assert any(all(0.55 <= left <= 0.82 for left in way) for way in (one_way, other_way))


def _middle(frame: np.ndarray) -> np.ndarray:
    return frame[frame.shape[0] // 2, frame.shape[1] // 2]


def _edge(frame: np.ndarray, column: int) -> np.ndarray:
    """What lies at one edge of the screen, halfway down."""
    middle = frame.shape[0] // 2
    return np.median(frame[middle - 6 : middle + 6, column], axis=0)


def _is(colour: np.ndarray, plain: tuple[int, int, int]) -> bool:
    return bool(np.abs(colour - np.array(plain)).max() <= SAME)


def _light(colour: np.ndarray, transfer: str) -> float:
    return float(light_of(colour, transfer))
