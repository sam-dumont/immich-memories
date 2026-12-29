"""Trip map and location card generation service.

Provides methods for generating trip-specific title screens:
- Animated satellite map fly-over (city zoom -> pan -> city zoom)
- Location interstitial cards between clips
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING

from immich_memories.processing.map_move_timing import StillMapTiming

if TYPE_CHECKING:
    from immich_memories.processing.trip_opening import TripOpening
    from immich_memories.titles.map_way import MapWay, Told

    from .generator import GeneratedScreen, TitleScreenConfig
    from .rendering_service import RenderingService

logger = logging.getLogger(__name__)


def location_card_stem(what: str) -> str:
    """A location card's file name: no place in it, since logs and traces show file names."""
    return f"location_{hashlib.sha256(what.encode()).hexdigest()[:12]}"


class TripService:
    """Generates trip map screens and location cards."""

    def __init__(
        self,
        config: TitleScreenConfig,
        rendering: RenderingService,
        output_dir: Path,
    ) -> None:
        self.config = config
        self._rendering = rendering
        self.output_dir = output_dir

    def generate_trip_map_screen(
        self,
        locations: list[tuple[float, float]],
        title_text: str,
        subtitle_text: str | None = None,
        home_lat: float | None = None,
        home_lon: float | None = None,
        location_names: list[str] | None = None,
        frame_progress: Callable[[int, int], None] | None = None,
        way: MapWay | None = None,
        opening: TripOpening | None = None,
        told: Told | None = None,
        still: StillMapTiming | None = None,
    ) -> GeneratedScreen:
        """Generate a trip map overview screen, with the `way` that was recorded of the trip and
        what is `told` of it.

        The camera flies from home, reporting its frames to ``frame_progress``. When nobody said
        where home is, a map that stands `still` shows its stops, unless all of the trip was
        recorded.
        """
        if (home_lat is None or home_lon is None) and opening is None:
            return self._generate_static_map(
                locations, title_text, location_names, still or StillMapTiming.of(len(locations))
            )
        home = locations[0] if home_lat is None or home_lon is None else (home_lat, home_lon)
        return self._generate_map_fly(
            locations, title_text, home, location_names, frame_progress, way, opening, told
        )

    def _generate_map_fly(
        self,
        destinations: list[tuple[float, float]],
        title_text: str,
        home: tuple[float, float],
        location_names: list[str] | None,
        frame_progress: Callable[[int, int], None] | None,
        way: MapWay | None,
        opening: TripOpening | None,
        told: Told | None,
    ) -> GeneratedScreen:
        """Animated satellite map fly-over from home to destinations."""
        from .generator import GeneratedScreen
        from .map_animation import create_map_fly_video

        width, height = self.config.output_resolution
        timing = self.config.map_move
        # A map move's own length, not the title's: the seconds past the title's are
        # added on top of the film's requested length (see processing/film_timeline).
        duration = opening.seconds if opening else timing.intro_seconds(home, destinations)

        output_path = self.output_dir / f"trip_map_fly_intro{self.config.output_suffix}"
        create_map_fly_video(
            departure=home,
            destinations=destinations,
            title_text=title_text,
            output_path=output_path,
            width=width,
            height=height,
            duration=duration,
            fps=self.config.fps,
            timing=timing,
            encoding_plan=self.config.encoding_plan,
            destination_names=location_names,
            animated_background=self.config.animated_background,
            frame_progress=frame_progress,
            way=way,
            opening=opening,
            ground=self.config.map_ground,
            totals=told.totals if told else (),
            going=told.going if told else None,
        )

        logger.info(f"Map fly animation generated: {output_path}")
        return GeneratedScreen(
            path=output_path,
            duration=duration,
            screen_type="trip_map",
        )

    def _generate_static_map(
        self,
        locations: list[tuple[float, float]],
        title_text: str,
        location_names: list[str] | None,
        timing: StillMapTiming,
    ) -> GeneratedScreen:
        """A map that stands still, for a trip nobody said the home of: the title, then the stops
        one after the other."""
        from .generator import GeneratedScreen
        from .map_animation import encode_map_frames
        from .map_still import still_map

        size = self.config.output_resolution
        fade_color = None if self.config.over_pictures else self.config.fade_color
        drawn = still_map(
            locations,
            location_names or [],
            size,
            self.config.map_ground,
            timing.stops,
        )
        output_path = self.output_dir / f"trip_map_intro{self.config.output_suffix}"
        output_path.parent.mkdir(parents=True, exist_ok=True)
        encode_map_frames(
            partial(drawn.frames, title_text, timing, self.config.fps, fade_color),
            size,
            timing.seconds,
            self.config.fps,
            output_path,
            self.config.encoding_plan,
        )
        logger.info(f"Trip map screen generated: {output_path}")
        return GeneratedScreen(path=output_path, duration=timing.seconds, screen_type="trip_map")

    def generate_location_move(
        self,
        location_name: str,
        came_from: tuple[float, float],
        destination: tuple[float, float],
        seconds: float,
        frame_progress: Callable[[int, int], None] | None = None,
        way: MapWay | None = None,
    ) -> GeneratedScreen:
        """A location card that flies from the last place to this one and holds on its name."""
        from .generator import GeneratedScreen
        from .map_animation import create_map_move_video

        width, height = self.config.output_resolution
        # The same place reached from elsewhere is another flight.
        flight = f"{location_name}|{came_from[0]:.3f},{came_from[1]:.3f}"
        if way is not None:
            flight += f"|{way.key}"
        output_path = self.output_dir / f"{location_card_stem(flight)}{self.config.output_suffix}"
        create_map_move_video(
            came_from,
            destination,
            location_name,
            output_path,
            seconds,
            width=width,
            height=height,
            fps=self.config.fps,
            timing=self.config.map_move,
            encoding_plan=self.config.encoding_plan,
            animated_background=self.config.animated_background,
            frame_progress=frame_progress,
            way=way,
            ground=self.config.map_ground,
        )
        return GeneratedScreen(path=output_path, duration=seconds, screen_type="location_card")
