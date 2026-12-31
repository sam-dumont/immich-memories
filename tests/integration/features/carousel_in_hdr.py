"""What the films of groups whose pictures come one after the other are measured by, in HDR."""

from __future__ import annotations

import numpy as np

from immich_memories.analysis.dynamic.group_places import SPARE
from immich_memories.processing.group_grids import CAROUSEL
from tests.integration.features.group_films import Film, _groups
from tests.integration.features.hdr_films import frame_at, light_of


def assert_the_cards_beside_the_middle_one_keep_their_light(hdr_film: Film, transfer: str) -> None:
    """An eighth of the values of ordinary video goes there, which leaves 74 % of the light."""
    made = hdr_film(CAROUSEL, transfer)

    for unit in _groups(made):
        # The plain film may lack a colour, and two cards can share one. Compare each card
        # with itself in the middle, halfway through its turn, when both neighbours show.
        # Spares share the entry time of the card they can replace.
        entries = sorted(set(made.enters_at(unit)))
        assert len(entries) == sum(not row.options.get(SPARE) for row in unit.pictures)
        half_turn = (entries[1] - entries[0]) / 2
        cards = [frame_at(made.film, at + half_turn) for at in entries]
        one_way, other_way = [], []
        for before, frame, after in zip(cards, cards[1:], cards[2:], strict=False):
            for left, right, found in ((before, after, one_way), (after, before, other_way)):
                found += [
                    _light(side, transfer) / _light(_middle(neighbour), transfer)
                    for side, neighbour in ((_edge(frame, 0), left), (_edge(frame, -1), right))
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


def _light(colour: np.ndarray, transfer: str) -> float:
    return float(light_of(colour, transfer))
