"""The place texts of a film, resolved by the app and carried to a render worker (#3245).

Naming places takes the geocoder's answers and the home country, which only the app has.
A worker that named them again from Immich's city showed a neighbouring town, or nothing.
So the render plan carries the finished texts and the worker draws them as given.

In privacy mode these texts are the relocated ones, as they are in the film.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from immich_memories.generate import GenerationParams


@dataclass(frozen=True)
class ShotPlace:
    """What one shot shows: `name` on a location card, `caption` over the picture."""

    # WHY: tracebacks and logs print reprs, and these say where a family was.
    name: str | None = field(default=None, repr=False)
    caption: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class FilmPlaces:
    """Every place text of the film. `trip_stops` is None when no opening map is drawn."""

    shots: Mapping[str, ShotPlace] = field(repr=False)
    trip_stops: tuple[tuple[float, float, str], ...] | None = field(default=None, repr=False)
    # The captions of a film with effects, by what plays: a group has one, and a town is named
    # where it comes up in the film's own order.
    captions: Mapping[str, str | None] = field(default_factory=dict, repr=False)

    def caption_of(self, key: str) -> str | None:
        if key in self.captions:
            return self.captions[key]
        shot = self.shots.get(key)
        return None if shot is None else shot.caption


def resolve_film_places(
    params: GenerationParams, cut: dict, shared_slots: Sequence[Sequence[str]] = ()
) -> FilmPlaces:
    """Name the planned cut's places through the same steps, in the same order, as a local render."""
    from immich_memories.generate_captions import locality_place_names, prepare_location_captions
    from immich_memories.generate_privacy import anonymize_clips_for_privacy, home_of_preset
    from immich_memories.generate_render import anonymized_params
    from immich_memories.generate_settings import build_title_settings
    from immich_memories.processing.editorial_timing import read_editorial_timeline
    from immich_memories.processing.planned_clips import planned_clips

    clips = planned_clips(params, cut["plan"]["clips"], Path())
    params = replace(params, timeline_plan=read_editorial_timeline(cut["timing"]))
    if params.privacy_mode:
        clips = anonymize_clips_for_privacy(clips, home_of_preset(params.memory_preset_params))
        params = anonymized_params(params)
    clips = locality_place_names(params, clips)
    titles = build_title_settings(params, params.config, clips)
    # A shared slot is captioned once, as its first shot (`compose_shared_slots`).
    beside = {asset_id for slot in shared_slots for asset_id in slot[1:]}
    captioned = prepare_location_captions(
        params, [clip for clip in clips if clip.asset_id not in beside], title_settings=titles
    )
    captions = {clip.asset_id: clip.caption_location_name for clip in captioned}
    stops = None
    if titles is not None and titles.trip_locations is not None:
        stops = tuple(
            (lat, lon, name)
            for (lat, lon), name in zip(
                titles.trip_locations, titles.trip_location_names, strict=True
            )
        )
    return FilmPlaces(
        {
            clip.asset_id: ShotPlace(clip.location_name, captions.get(clip.asset_id))
            for clip in clips
        },
        stops,
    )
