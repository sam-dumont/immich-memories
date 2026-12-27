"""Realistic, media-aware duration planning for automatic memories."""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from itertools import chain
from typing import Any

from immich_memories.analysis.clips.budget import still_floor
from immich_memories.api.models import Asset, VideoClipInfo
from immich_memories.planning.distinct_shots import distinct_shots
from immich_memories.planning.event_shots import event_shots
from immich_memories.planning.one_event import is_one_event

# What set a film's length, in the words a run record and a log line use.
DURATION_FROM_MATERIAL = "the material"
DURATION_FROM_DURATION_FLAG = "--duration"
DURATION_FROM_SHORT_FORM = "--short-form"
DURATION_FROM_PRESET = "the preset floor"

_TRIP_BASE_SECONDS = 30.0
_TRIP_SECONDS_PER_ACTIVE_DAY = 10.0
_TRIP_MIN_EDITORIAL_SECONDS = 60.0
_TRIP_MAX_EDITORIAL_SECONDS = 300.0
# A special day runs as long as its distinct shots allow, up to three minutes: a rich day is a
# full short film, a thin one stays short (owner, #2772). Its material is measured the way every
# film's is (`_Material.diverse_capacity_seconds`, #2099).
SPECIAL_DAY_MAX_SECONDS = 180.0
# An album of one event is the same kind of film.
EVENT_MAX_SECONDS = SPECIAL_DAY_MAX_SECONDS
# The maps of one outing with a recorded route: one after the title, one before the finish, and one
# for every full four hours between them. An outing under an hour gets one. A quarter of the film at
# most: where they don't fit, whole maps are left out.
MAP_SECONDS = 6.6
# How many of them a film at its three minutes still shows, in the place of pictures without a star.
_MAPS_KEPT = 2
_MAPS_SHARE = 0.25
_MAPS_AT_THE_ENDS = 2
_MAP_EVERY_SECONDS = 4 * 3600.0
_ONE_MAP_UNDER_SECONDS = 3600.0
_MOST_MAPS = 5
# However thin the day, a special day keeps this much of its pictures, its titles on top: shorter
# is not a day (owner, 28 Sep).
SPECIAL_DAY_MIN_CONTENT_SECONDS = 30.0
# The owner's floor for proposing a day at all (`occasion.MIN_FILM_SECONDS`): a film that shows
# this much is worth sending, whatever its type aimed for.
AUTOMATIC_FILM_ENOUGH_SECONDS = 30.0
_DURATION_ROUNDING_SECONDS = 5.0

# A trip and an album have no calendar period to measure coverage against:
# their span is whatever their media turns out to cover.
_TRIP_CURVE_TYPES = ("trip", "album")


@dataclass(frozen=True, slots=True)
class DurationDecision:
    """How long a film runs, and what decided it.

    ``source`` is one of the four things that can set a length: an explicit
    ``--duration``, a ``--short-form`` preset, the material the period holds,
    or the type's preset floor when the period holds nothing to measure.

    ``seconds`` is what the pictures and titles take. ``map_seconds`` is the maps' own time on top
    of it, which no picture may fill.
    """

    seconds: float
    source: str
    photographed_days: int = 0
    editorial_seconds: float = 0.0
    capacity_seconds: float = 0.0
    map_seconds: float = 0.0

    def as_record(self) -> dict[str, float | int | str]:
        """The fields a run record carries so a reader can see why a film is this long."""
        record: dict[str, float | int | str] = {
            "seconds": round(self.seconds, 2),
            "source": self.source,
            "photographed_days": self.photographed_days,
            "editorial_seconds": round(self.editorial_seconds, 2),
            "capacity_seconds": round(self.capacity_seconds, 2),
        }
        if self.map_seconds:
            record["map_seconds"] = round(self.map_seconds, 2)
        return record

    def sentence(self) -> str:
        """One line for the log and the console."""
        if self.source != DURATION_FROM_MATERIAL:
            return f"Duration {self.seconds:.0f}s, set by {self.source}"
        return (
            f"Duration {self.seconds:.0f}s, set by {self.source}: "
            f"{self.photographed_days} photographed days "
            f"(editorial {self.editorial_seconds:.0f}s, "
            f"capacity {self.capacity_seconds:.0f}s)"
            + (f", and {self.map_seconds:.0f}s of maps" if self.map_seconds else "")
        )


def trip_editorial_duration_seconds(active_days: int) -> float:
    """Return the bounded editorial target before media-capacity adjustment."""
    if active_days <= 0:
        return 0.0
    return min(
        _TRIP_MAX_EDITORIAL_SECONDS,
        max(
            _TRIP_MIN_EDITORIAL_SECONDS,
            _TRIP_BASE_SECONDS + active_days * _TRIP_SECONDS_PER_ACTIVE_DAY,
        ),
    )


def map_seconds(outing_seconds: float) -> float:
    """The time an outing's maps get, from how long its recordings say it took.

    0.0 when there is no recording. Known before selection: it reads no picture and no position.
    """
    if outing_seconds <= 0.0:
        return 0.0
    if outing_seconds < _ONE_MAP_UNDER_SECONDS:
        return MAP_SECONDS
    maps = _MAPS_AT_THE_ENDS + int(outing_seconds // _MAP_EVERY_SECONDS)
    return min(_MOST_MAPS, maps) * MAP_SECONDS


def _shared_with_maps(
    photo_seconds: float, starred_seconds: float, outing_seconds: float
) -> tuple[float, float]:
    """An event's three minutes, split between its pictures and its outing's maps.

    Maps go on top of the pictures while there is room. A full film gives up to two maps the place
    of pictures without a star; ``starred_seconds`` is what the starred ones and the titles need.
    """
    wanted = min(
        round(map_seconds(outing_seconds) / MAP_SECONDS),
        _whole_maps(photo_seconds * _MAPS_SHARE / (1 - _MAPS_SHARE)),
    )
    on_top = min(wanted, _whole_maps(EVENT_MAX_SECONDS - photo_seconds))
    for maps in range(min(wanted, _MAPS_KEPT), on_top, -1):
        left = _rounded_down(EVENT_MAX_SECONDS - maps * MAP_SECONDS)
        if starred_seconds <= left:
            return left, maps * MAP_SECONDS
    return photo_seconds, on_top * MAP_SECONDS


def _whole_maps(seconds: float) -> int:
    return max(0, int(seconds / MAP_SECONDS + 1e-9))


def _asset_day(asset: Asset) -> date:
    # The day the picture's own clock showed, as Immich's timeline files it (#2355).
    return asset.local_taken_at.date()


@dataclass(frozen=True, slots=True)
class _Material:
    """The shots a period holds, gathered by the day they fell on."""

    shots_by_day: dict[date, list[dict[str, Any]]]

    @classmethod
    def of(
        cls,
        clips: Sequence[VideoClipInfo],
        photos: Sequence[Asset],
        *,
        clip_limit: float,
    ) -> _Material:
        shots_by_day: dict[date, list[dict[str, Any]]] = defaultdict(list)
        for clip in clips:
            duration = min(max(0.0, clip.duration_seconds), clip_limit)
            shots_by_day[_asset_day(clip.asset)].append(
                {
                    "taken": clip.asset.file_created_at,
                    "seconds": duration,
                    "kind": "video",
                    "thumbhash": clip.asset.thumbhash,
                    "starred": clip.asset.is_favorite,
                }
            )
        for photo in photos:
            shots_by_day[_asset_day(photo)].append(
                {
                    "taken": photo.file_created_at,
                    "seconds": 0.0,
                    "kind": "photo",
                    "thumbhash": photo.thumbhash,
                    "starred": photo.is_favorite,
                }
            )
        return cls(shots_by_day.copy())

    @property
    def photographed_days(self) -> int:
        return len(self.shots_by_day)

    def diverse_capacity_seconds(self, *, still_duration: float, title_seconds: float) -> float:
        """What the editor can fill: a day's distinct shots, videos at their own length
        and stills at the editor's still length (#2083), with no flat per-day ceiling --
        a dense day is not held to the same cap as a quiet one. A burst of frames sharing
        one timestamp is one shot, the same rule the depth fill spends slots by, so the
        two can never size a day differently.
        """
        return title_seconds + sum(
            _seconds_of(distinct_shots(shots), still_duration)
            for shots in self.shots_by_day.values()
        )

    def event_capacity_seconds(
        self, *, still_duration: float, starred_duration: float, title_seconds: float
    ) -> float:
        """What an event can fill, its busy minutes counted (`planning.event_shots`)."""
        shots = event_shots(list(chain.from_iterable(self.shots_by_day.values())))
        starred = [shot for shot in shots if shot["starred"]]
        others = [shot for shot in shots if not shot["starred"]]
        return (
            title_seconds
            + _seconds_of(starred, starred_duration)
            + _seconds_of(others, still_duration)
        )

    def starred_seconds(self, *, still_duration: float, title_seconds: float) -> float:
        """What an event's starred shots alone fill, by whichever rule finds more of them."""
        starred = _Material(
            {day: [s for s in shots if s["starred"]] for day, shots in self.shots_by_day.items()}
        )
        needs = {"still_duration": still_duration, "title_seconds": title_seconds}
        return max(
            starred.diverse_capacity_seconds(**needs),
            starred.event_capacity_seconds(starred_duration=still_duration, **needs),
        )


def _seconds_of(shots: Sequence[Mapping[str, Any]], still_duration: float) -> float:
    """Videos at their own length, stills at the editor's."""
    return sum(shot["seconds"] if shot["kind"] == "video" else still_duration for shot in shots)


def decide_memory_duration(
    clips: Sequence[VideoClipInfo],
    photos: Sequence[Asset],
    *,
    requested_seconds: float | None,
    requested_source: str,
    preset_seconds: float | None,
    memory_type: str | None,
    avg_clip_duration: float,
    photo_duration: float,
    title_duration: float,
    ending_duration: float,
    outing_seconds: float = 0.0,
) -> DurationDecision:
    """Fit a memory's runtime to the material discovery actually found.

    A length the run was told to use is returned untouched; otherwise the type's
    editorial curve proposes a length and the diverse excerpts the period holds
    cap it, so no film is longer than the editor can fill. A period with nothing
    in it keeps its preset rather than collapsing to zero.

    ``outing_seconds`` is how long the event's recorded route took, 0.0 without one. A film about
    one event gets its maps' time on top (`map_seconds`), inside the same three minutes: a full film
    gives two maps the place of pictures without a star. A length the run was told to use gets none: a map there may only take seconds the
    finished cut left free.
    """
    if requested_seconds is not None:
        return DurationDecision(float(requested_seconds), requested_source)

    floor_seconds = max(0.0, float(preset_seconds or 0.0))
    material = _Material.of(clips, photos, clip_limit=max(0.0, avg_clip_duration))
    if material.photographed_days == 0:
        return DurationDecision(floor_seconds, DURATION_FROM_PRESET)

    editorial_seconds = _editorial_target(
        memory_type,
        floor_seconds,
        photographed_days=material.photographed_days,
    )
    titles = max(0.0, title_duration) + max(0.0, ending_duration)
    still_duration = max(0.0, photo_duration)
    capacity_seconds = material.diverse_capacity_seconds(
        still_duration=still_duration, title_seconds=titles
    )
    fitted_seconds = _rounded_down(min(editorial_seconds, capacity_seconds))
    maps = 0.0
    if is_one_event(memory_type, material.shots_by_day):
        # Its hours decide, not the calendar curve; what the curve gave is the least it gets.
        event_seconds = material.event_capacity_seconds(
            # What a supporting still holds in the cut. Counted at the full photo duration, the
            # announced length ran a quarter past what the cut could fill.
            still_duration=max(0.0, still_floor(still_duration)),
            starred_duration=still_duration,
            title_seconds=titles,
        )
        fitted_seconds = max(fitted_seconds, _rounded_down(min(EVENT_MAX_SECONDS, event_seconds)))
        editorial_seconds = max(editorial_seconds, fitted_seconds)
        capacity_seconds = max(capacity_seconds, event_seconds)
    if memory_type == "special_day":
        fitted_seconds = max(fitted_seconds, SPECIAL_DAY_MIN_CONTENT_SECONDS + titles)
    if is_one_event(memory_type, material.shots_by_day):
        fitted_seconds, maps = _shared_with_maps(
            fitted_seconds,
            material.starred_seconds(still_duration=still_duration, title_seconds=titles),
            outing_seconds,
        )
    return DurationDecision(
        seconds=fitted_seconds if fitted_seconds > 0.0 else floor_seconds,
        source=DURATION_FROM_MATERIAL if fitted_seconds > 0.0 else DURATION_FROM_PRESET,
        photographed_days=material.photographed_days,
        editorial_seconds=editorial_seconds,
        capacity_seconds=capacity_seconds,
        map_seconds=maps,
    )


def automatic_film_floor(
    decision: DurationDecision, *, memory_type: str | None, title_seconds: float
) -> float:
    """The least a film nobody asked for has to show, in seconds of content.

    Half of what its type aims for, titles aside, and never more than
    `AUTOMATIC_FILM_ENOUGH_SECONDS`: a long film that came out shorter is still a film. The aim is
    the type's own length, not the one fitted to a handful of pictures, or a month of three
    pictures would count as full. A special day has no length of its own: its curve is a
    ceiling, so what the run was sized to is its aim.
    """
    own_length = 0.0 if memory_type == "special_day" else decision.editorial_seconds
    aim = max(decision.seconds, own_length) - max(0.0, title_seconds)
    return min(AUTOMATIC_FILM_ENOUGH_SECONDS, max(0.0, aim) / 2)


def _editorial_target(
    memory_type: str | None,
    preset_seconds: float,
    *,
    photographed_days: int,
) -> float:
    """The length this type's own curve asks for, before capacity caps it."""
    if memory_type in _TRIP_CURVE_TYPES:
        return trip_editorial_duration_seconds(photographed_days)
    if memory_type == "special_day":
        return SPECIAL_DAY_MAX_SECONDS
    return preset_seconds


def _rounded_down(seconds: float) -> float:
    return math.floor(seconds / _DURATION_ROUNDING_SECONDS) * _DURATION_ROUNDING_SECONDS
