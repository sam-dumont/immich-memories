"""The dynamic plan: what a film shows differently from its cut, and its form on disk.

The cut stays the film's full record. The plan lies over it and names only the units that are
more than a plain shot: a `shot` with an effect, a `group` of pictures, a `run` of pictures one
after the other, a `join` between two shots, or a `passage` from one to the next. `lengths` holds
the photos on their own that last longer or shorter to make room for them. Everything else plays
as the cut has it. Units point at pictures by asset id, never by position. A unit made only of
extra pictures (an opening, an ending, a run of faces) stands between the cut's shots, where `at`
says.

The format grows without breaking (`dynamic-plan-v1`):

* a reader ignores keys it doesn't know and defaults the ones that are missing;
* a unit whose kind or effect a reader can't handle is left out alone, and its shots play plainly;
* what one effect needs (boxes, a camera, an easing) goes in `options`, on the unit or on a
  picture of it.

Only a change that would make an older reader draw something wrong takes a new format name.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
from collections.abc import Mapping
from dataclasses import dataclass, field, fields
from typing import Any

from immich_memories.processing.group_grids import WALL

__all__ = [
    "ABOUT_OUTING",
    "AFTER",
    "BEFORE",
    "ENDING",
    "GROUP",
    "JOIN",
    "OPENING",
    "PASSAGE",
    "RUN",
    "SHOT",
    "DynamicPlan",
    "Need",
    "Passage",
    "Picture",
    "Unit",
    "plan_from",
    "plan_record",
    "stored_unit",
]

logger = logging.getLogger(__name__)

FORMAT = "dynamic-plan-v1"

SHOT = "shot"
GROUP = "group"
RUN = "run"
JOIN = "join"
PASSAGE = "passage"

# The option of a passage in a film that is about its outing (`route_passages`): the seconds the
# film may run past its cut for it, and no shot gets shorter.
ABOUT_OUTING = "about_outing"

# Where a unit without any shot of the cut stands: right after the title, right before the
# ending, or beside its `anchor`, on the anchor's own side of any card between them.
OPENING = "opening"
ENDING = "ending"
BEFORE = "before"
AFTER = "after"


@dataclass(frozen=True, slots=True)
class Picture:
    """One picture of a unit: a shot of the cut that moved in (`chosen`), or an `extra` one.

    `enters` is when it comes in, in beats from the start of a group shown at its comfortable
    length. The song's own beats decide the moment when there is a song.

    An extra picture says when it was `taken_at` (RFC 3339, on its own clock): it may only show
    where the film is at that date. `starred` is how a maker says it knows that a chosen one is
    a favourite and takes it all the same.
    """

    asset_id: str
    role: str = "chosen"
    enters: float | None = None
    taken_at: str | None = None
    starred: bool = False
    options: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Need:
    """The beats a layout needs to be looked at with this many pictures: never fewer than
    `least`, and `comfortable` when the film can afford it."""

    pictures: int
    least: float
    comfortable: float


@dataclass(frozen=True, slots=True)
class Unit:
    """One thing on screen that isn't a plain shot.

    * `group` and `run`: `needs` says how long the layout takes, for all its pictures and for
      every smaller number it can be drawn with when a source is missing. `beats` is the length
      the film gave it; a maker leaves it out. `leaves` is when its pictures start to go, in
      the same beats as `Picture.enters`. One with only extra pictures says where it stands
      with `at`, and `anchor` for the shot it stands beside.
    * `shot`: one picture. `seconds` is its time on screen, None for the cut's own, and
      `speed` how fast its source plays. Only a speed ramp may take longer on screen.
    * `join`: the last picture before it and the first after it. It takes no time.
    * `passage`: something with a length of its own between two shots that follow each other.
      `beside` names the shot before it and the one after it, None for the title or the ending.
      It may show extra pictures, never one of the cut, and `needs` has a row for none of them.
    """

    kind: str
    pictures: tuple[Picture, ...]
    effect: str | None = None
    beats: float | None = None
    seconds: float | None = None
    speed: float | None = None
    needs: tuple[Need, ...] = ()
    leaves: float | None = None
    at: str | None = None
    anchor: str | None = None
    beside: tuple[str | None, ...] = ()
    options: Mapping[str, Any] = field(default_factory=dict)

    @property
    def key(self) -> str:
        """What the film calls it: its first shot, or a name of its own when it has none."""
        if self.beside:
            return "-".join([self.kind, *(asset_id or "film" for asset_id in self.beside)])
        return next(iter(self.chosen), f"unit-{self.pictures[0].asset_id}")

    @property
    def chosen(self) -> tuple[str, ...]:
        """The shots of the cut this unit names, in its own order."""
        return tuple(row.asset_id for row in self.pictures if row.role == "chosen")

    @property
    def extra(self) -> tuple[str, ...]:
        """The pictures it shows beside its own shots."""
        return tuple(row.asset_id for row in self.pictures if row.role != "chosen")

    @property
    def repeated(self) -> frozenset[str]:
        """Only a closing wall can show shots already seen in the film."""
        if self.kind != GROUP or self.effect != WALL:
            return frozenset()
        return frozenset(
            row.asset_id
            for row in self.pictures
            if row.role == "extra" and row.options.get("again")
        )

    @property
    def added(self) -> tuple[str, ...]:
        """Pictures to get from outside the cut, in the order the unit shows them."""
        repeated = self.repeated
        return tuple(key for key in self.extra if key not in repeated)


@dataclass(frozen=True, slots=True)
class Passage:
    """Shots of the cut that stand together: a stretch about one subject, in a film that otherwise
    runs by date. All of them stand where the last one is, in the cut's own order."""

    shots: tuple[str, ...]
    # What its group is, for the groups next to it to be something else. It is not stored.
    kind: str = field(default="", compare=False)


@dataclass(frozen=True, slots=True)
class DynamicPlan:
    """A cut's units, the seconds of the photos around them that changed, its seed, and the
    beat everything was counted with before any music existed. Any machine draws all of it. The units lie over the cut
    with its `passages` in place (`passages.arranged`)."""

    units: tuple[Unit, ...]
    seed: int
    beat_seconds: float
    lengths: Mapping[str, float] = field(default_factory=dict)
    passages: tuple[Passage, ...] = ()
    # What a photo of this cut gets, when that isn't the setting's.
    photo_seconds: float | None = None
    # How much longer than it was allowed the film may get; plans from before this don't say.
    may_grow: float = math.inf


def _digest(record: Mapping[str, Any]) -> str:
    body = {key: value for key, value in record.items() if key != "sha256"}
    return hashlib.sha256(
        json.dumps(body, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def plan_record(plan: DynamicPlan) -> dict[str, Any]:
    """The plan as JSON values, sealed with a digest of everything in it."""
    record = {
        "format": FORMAT,
        "seed": plan.seed,
        "beat_seconds": plan.beat_seconds,
        "units": [_unit_record(unit) for unit in plan.units],
        "lengths": dict(plan.lengths),
        "passages": [list(passage.shots) for passage in plan.passages],
    }
    if plan.photo_seconds is not None:
        record["photo_seconds"] = plan.photo_seconds
    if math.isfinite(plan.may_grow):
        record["may_grow"] = plan.may_grow
    return record | {"sha256": _digest(record)}


def _unit_record(unit: Unit) -> dict[str, Any]:
    return _without_defaults(unit) | {
        "pictures": [_without_defaults(picture) for picture in unit.pictures],
        "needs": [_without_defaults(need) for need in unit.needs],
    }


def _without_defaults(part: Unit | Picture | Need) -> dict[str, Any]:
    values = {row.name: getattr(part, row.name) for row in fields(part)}
    return {
        key: _plain(value)
        for key, value in values.items()
        if value is not None and value is not False and value not in ({}, ())
    }


def _plain(value: Any) -> Any:
    """Read-only data back as JSON's own: a maker may hand on what it read in the cut."""
    if isinstance(value, Mapping):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_plain(item) for item in value]
    if isinstance(value, set | frozenset):
        return sorted(_plain(item) for item in value)
    return value


def stored_unit(unit: Unit) -> Unit:
    """The unit as a render will read it back: its own copy, holding JSON values only."""
    return _unit_from(json.loads(json.dumps(_unit_record(unit), allow_nan=False)))


def plan_from(record: Any) -> DynamicPlan:
    """Read a stored plan. Raises `ValueError` when it was changed or is of another format."""
    if not isinstance(record, dict) or record.get("format") != FORMAT:
        raise ValueError("The dynamic plan has a format this version doesn't know")
    if record.get("sha256") != _digest(record):
        raise ValueError("The dynamic plan changed after it was written")
    try:
        return DynamicPlan(
            units=tuple(_readable(record["units"])),
            seed=int(record["seed"]),
            beat_seconds=float(record["beat_seconds"]),
            lengths={key: float(value) for key, value in record.get("lengths", {}).items()},
            passages=tuple(Passage(tuple(shots)) for shots in record.get("passages", ())),
            photo_seconds=record.get("photo_seconds"),
            may_grow=float(record.get("may_grow", math.inf)),
        )
    except (AttributeError, KeyError, TypeError) as error:
        raise ValueError("The dynamic plan is incomplete") from error


def _readable(rows: list[Any]) -> list[Unit]:
    units = []
    for row in rows:
        try:
            units.append(_unit_from(row))
        except (AttributeError, KeyError, TypeError, ValueError):
            # WHY: a later version may shape a unit in a way this one can't read; the others stand.
            logger.debug("A unit of the dynamic plan could not be read", exc_info=True)
    return units


def _unit_from(row: Mapping[str, Any]) -> Unit:
    return Unit(
        kind=str(row["kind"]),
        pictures=tuple(
            Picture(
                str(entry["asset_id"]),
                entry.get("role", "chosen"),
                entry.get("enters"),
                entry.get("taken_at"),
                entry.get("starred") is True,
                entry.get("options", {}),
            )
            for entry in row["pictures"]
        ),
        effect=row.get("effect"),
        beats=row.get("beats"),
        seconds=row.get("seconds"),
        speed=row.get("speed"),
        needs=tuple(
            Need(int(need["pictures"]), float(need["least"]), float(need["comfortable"]))
            for need in row.get("needs", ())
        ),
        leaves=row.get("leaves"),
        at=row.get("at"),
        anchor=row.get("anchor"),
        beside=tuple(row.get("beside", ())),
        options=row.get("options", {}),
    )
