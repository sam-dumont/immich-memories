"""The film's own joins: which one stands on a cut, and what it needs from the two shots.

A drawn join stands on a straight cut and takes no time of its own: the film's length, its sound
and its beats stay as they are. Both shots only show on a little past the cut while it plays.

* `whip`: the camera swings from one picture to the next.
* `punch`: it dives into the picture and comes out of the next one.
* `colour`: the next picture opens in a soft shape, inside two bands of its own colours.
* `inset`: the next picture comes in small, beside the faces, and grows until it is the shot.

Three more need two particular shots, and something known about them (`FOUND_JOINS`):

* `opening`: the camera walks through an arch, a doorway or a ring; the next shot is behind it.
* `crossing`: something passes the lens, and the next shot is behind it.
* `carry_on`: somebody walks on from one video into the next.

`join_drawings`, `join_outlines`, `join_crossing` and `join_carry_on` have how each of them looks.
A card over the film's pictures has joins of its own on either side (`card_joins`), which every
such card gets. Two more belong to a route map between two shots, and are planned with it, never
on their own (`join_flights`):

* `landing`: the shot before the map shrinks to the place where it was taken.
* `take_off`: the shot after it grows out of its own place.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from immich_memories.processing.card_joins import (
    CARD_SPANS,
    IntoCard,
    OutOfCard,
    OutOfTitle,
)
from immich_memories.processing.group_leans import LEAN
from immich_memories.processing.join_canvas import JOIN_RATE, Canvas
from immich_memories.processing.join_carry_on import CARRY_ON_SPAN, CarryOn
from immich_memories.processing.join_crossing import Crossing
from immich_memories.processing.join_drawings import (
    SPANS,
    ColourShape,
    Inset,
    JoinDrawing,
    Punch,
    Whip,
)
from immich_memories.processing.join_flights import (
    LANDING_SPAN,
    TAKE_OFF_SPAN,
    Landing,
    TakeOff,
)
from immich_memories.processing.join_geometry import card_spot, leaning_card, opening_spot
from immich_memories.processing.join_outlines import Opening
from immich_memories.processing.picture_mix import Ordinary, ordinary_values

__all__ = [
    "CARD_JOINS",
    "CARRY_ON",
    "COLOUR",
    "CROSSING",
    "DRAWN_JOINS",
    "FOUND_JOINS",
    "INSET",
    "INTO_CARD",
    "LANDING",
    "OPENING",
    "OUT_OF_CARD",
    "OUT_OF_TITLE",
    "PLACED_JOINS",
    "PLAYED_JOINS",
    "PUNCH",
    "TAKE_OFF",
    "WHIP",
    "DrawnJoin",
    "PlayedJoin",
    "join_frames_around",
    "played_join",
]

WHIP = "whip"
PUNCH = "punch"
COLOUR = "colour"
INSET = "inset"
INTO_CARD = "into_card"
OUT_OF_CARD = "out_of_card"
OUT_OF_TITLE = "out_of_title"
OPENING = "opening"
CROSSING = "crossing"
CARRY_ON = "carry_on"
LANDING = "landing"
TAKE_OFF = "take_off"

_CHOSEN: Mapping[str, type[JoinDrawing]] = {
    WHIP: Whip,
    PUNCH: Punch,
    COLOUR: ColourShape,
    INSET: Inset,
    OPENING: Opening,
    CROSSING: Crossing,
    CARRY_ON: CarryOn,
}
_SPANS = {
    **SPANS,
    **CARD_SPANS,
    Opening: (44, 32),
    Crossing: (24, 24),
    CarryOn: CARRY_ON_SPAN,
    Landing: LANDING_SPAN,
    TakeOff: TAKE_OFF_SPAN,
}
_BESIDE_CARDS: Mapping[str, type[JoinDrawing]] = {
    INTO_CARD: IntoCard,
    OUT_OF_CARD: OutOfCard,
    OUT_OF_TITLE: OutOfTitle,
}
_FLIGHTS: Mapping[str, type[JoinDrawing]] = {LANDING: Landing, TAKE_OFF: TakeOff}
_DRAWINGS = {**_CHOSEN, **_BESIDE_CARDS, **_FLIGHTS}
# The ones a film's plan chooses, the ones its cards bring, and all it can play.
DRAWN_JOINS = frozenset(_CHOSEN)
CARD_JOINS = frozenset(_BESIDE_CARDS)
PLAYED_JOINS = frozenset(_DRAWINGS)
# Those that only two particular shots allow.
FOUND_JOINS = frozenset({OPENING, CROSSING, CARRY_ON})
# Those that use a part of a picture, and so have to know where it is on the frame.
PLACED_JOINS = frozenset({OPENING, CROSSING})
# Those that see to an HDR film's values themselves. Behind a card's words a picture must be dark:
# ordinary values would leave it lighter in HLG, and the words harder to read.
_IN_FILM_VALUES = CARD_JOINS

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class DrawnJoin:
    """The join a shot goes into `into` with. `options` has its seed and what the seed gave it,
    and the faces of the first picture."""

    effect: str
    into: str
    options: Mapping[str, Any] = field(default_factory=dict)


def join_frames_around(effect: str, fps: float) -> tuple[int, int]:
    """The film's frames a join shows before the cut, and after it."""
    before, after = _SPANS[_DRAWINGS[effect]]
    return math.ceil(before * fps / JOIN_RATE), math.ceil(after * fps / JOIN_RATE)


@dataclass(frozen=True, slots=True)
class PlayedJoin:
    """A join at its place in the film: the frames it takes on both sides of the cut."""

    drawing: JoinDrawing
    before: int
    after: int
    fps: float
    # An HDR film's pictures are drawn on in ordinary video's values.
    space: Ordinary | None = None

    def draw(
        self, outgoing: np.ndarray, incoming: np.ndarray, index: int, out: np.ndarray
    ) -> np.ndarray:
        """Frame `index` of the join: written into `out`, or one of the two shots' own."""
        at = (index - self.before) * JOIN_RATE / self.fps
        if self.space is None:
            return self.drawing.draw(outgoing, incoming, at, out)
        return self.space.draw(
            lambda old, new, onto: self.drawing.draw(old, new, at, onto), outgoing, incoming, out
        )

    def plain(self, outgoing: np.ndarray, incoming: np.ndarray, index: int) -> np.ndarray:
        """The same frame of the straight cut the join stands on."""
        return outgoing if index < self.before else incoming


def played_join(join: DrawnJoin, canvas: Canvas) -> PlayedJoin | None:
    """The join on a film of this shape, or None where it has no place: the cut stays plain."""
    space = None if join.effect in _IN_FILM_VALUES else ordinary_values(canvas)
    try:
        drawn_on = canvas if space is None else space.canvas
        drawing = _DRAWINGS[join.effect](drawn_on, _options_here(join, canvas))
    except Exception:  # WHY: a join is worth no film: read from a file, which may be damaged
        logger.warning("A join between two shots could not be prepared; they cut plainly instead")
        logger.debug("A join could not be prepared", exc_info=True)
        return None
    return PlayedJoin(drawing, *join_frames_around(join.effect, canvas.fps), canvas.fps, space)


def _options_here(join: DrawnJoin, canvas: Canvas) -> dict[str, Any]:
    """The join's options with its spot on this frame. Raises when the faces leave it none."""
    options = dict(join.options)
    if join.effect not in {COLOUR, INSET}:
        return options
    where = options["faces"], float(options["picture"]), canvas.frame_units, options["seed"]
    side = options.get("side", 1)
    at = (
        opening_spot(*where, side, float(options["following"]))
        if join.effect == COLOUR
        else card_spot(*where, side)
    )
    if at is None:
        raise ValueError("The faces leave no room for this join")
    if join.effect == INSET:
        options["tilt"], at = leaning_card(*where[:3], at, options.get(LEAN, 0.0))
    return options | {"at": at}
