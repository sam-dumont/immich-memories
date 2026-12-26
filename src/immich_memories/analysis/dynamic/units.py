"""The dynamic plan: what a film shows differently from its cut, and its form on disk.

The cut stays the film's full record. The plan lies over it and names only the units that are
more than a plain shot: a `shot` with an effect, a `group` of pictures, a `run` of pictures one
after the other, or a `join` between two shots. `lengths` holds the photos on their own that
last longer or shorter to make room for them. Everything else plays as the cut has it. Units
point at pictures by asset id, never by position.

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
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from typing import Any

__all__ = [
    "GROUP",
    "JOIN",
    "RUN",
    "SHOT",
    "DynamicPlan",
    "Need",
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


@dataclass(frozen=True, slots=True)
class Picture:
    """One picture of a unit: a shot of the cut that moved in (`chosen`), or an `extra` one.

    `enters` is when it comes in, in beats from the start of a group shown at its comfortable
    length. The song's own beats decide the moment when there is a song.
    """

    asset_id: str
    role: str = "chosen"
    enters: float | None = None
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
      the same beats as `Picture.enters`.
    * `shot`: one picture. `seconds` is its time on screen, None for the cut's own, and
      `speed` how fast its source plays. It never lasts longer than the cut gave it.
    * `join`: the last picture before it and the first after it. It takes no time.

    `switch` names the setting (`effects.<switch>`) that turns the unit off, None for one only
    `effects.enabled` does.
    """

    kind: str
    pictures: tuple[Picture, ...]
    effect: str | None = None
    beats: float | None = None
    seconds: float | None = None
    speed: float | None = None
    needs: tuple[Need, ...] = ()
    leaves: float | None = None
    switch: str | None = None
    options: Mapping[str, Any] = field(default_factory=dict)

    @property
    def chosen(self) -> tuple[str, ...]:
        """The shots of the cut this unit names, in its own order."""
        return tuple(row.asset_id for row in self.pictures if row.role == "chosen")

    @property
    def extra(self) -> tuple[str, ...]:
        """The pictures it shows that the cut doesn't have."""
        return tuple(row.asset_id for row in self.pictures if row.role != "chosen")


@dataclass(frozen=True, slots=True)
class DynamicPlan:
    """A cut's units, the seconds of the photos around them that changed, its seed, and the beat
    everything was counted with before any music existed."""

    units: tuple[Unit, ...]
    seed: int
    beat_seconds: float
    lengths: Mapping[str, float] = field(default_factory=dict)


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
    }
    return record | {"sha256": _digest(record)}


def _unit_record(unit: Unit) -> dict[str, Any]:
    pictures = [_without_defaults(asdict(picture)) for picture in unit.pictures]
    return _without_defaults(asdict(unit)) | {"pictures": pictures}


def _without_defaults(values: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in values.items() if value not in (None, {}, ())}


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
        switch=row.get("switch"),
        options=row.get("options", {}),
    )
