"""Timeline dividers between clips: month, year, and location cards."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import date, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from immich_memories.processing.assembly_config import AssemblyClip
from immich_memories.processing.join_policy import clip_facts
from immich_memories.processing.location_card_route import (
    HomeArea,
    RouteStop,
    home_area,
    location_card_moves,
)
from immich_memories.processing.map_move_timing import map_move_timing_of
from immich_memories.progress_text import Stage, coded

if TYPE_CHECKING:
    from immich_memories.titles.generator import GeneratedScreen
    from immich_memories.titles.map_way import MapWay

logger = logging.getLogger(__name__)


class DividerCardGenerator(Protocol):
    """The slice of TitleScreenGenerator the planner needs to render a divider."""

    def generate_month_divider(
        self,
        month: int,
        year: int | None = ...,
        is_birthday_month: bool = ...,
    ) -> GeneratedScreen: ...

    def generate_year_divider(self, year: int) -> GeneratedScreen: ...

    def generate_location_card_screen(self, location_name: str) -> GeneratedScreen: ...

    def generate_location_move_screen(
        self,
        location_name: str,
        came_from: tuple[float, float],
        destination: tuple[float, float],
        seconds: float,
        frame_progress: Callable[[int, int], None] | None = ...,
        way: MapWay | None = ...,
    ) -> GeneratedScreen: ...


class CardProgress:
    """One progress step per divider card, and the frames of a card that reports them.

    The fraction runs from 0 to 1 over the cards and only moves forward; the caller scales
    it into its own stage. A render worker's stall guard reads an unchanged message as a
    dead worker, so a long run of cards must not hide behind one line (#2694).
    """

    def __init__(
        self, callback: Callable[[float, str], None] | None, stage: Stage, total: int
    ) -> None:
        self._callback = callback
        self._stage = stage
        self._total = max(total, 1)
        self._index = 0

    def card(self, index: int) -> None:
        """Announce the card at ``index`` (0-based) before it renders."""
        self._index = index
        if self._callback:
            self._callback(
                index / self._total, coded(self._stage, index=index + 1, count=self._total)
            )

    def frames(self, done: int, total: int) -> None:
        """Report the current card's rendered frames; the count is part of the message."""
        if self._callback:
            share = min(1.0, done / max(total, 1))
            message = coded(
                self._stage, index=self._index + 1, count=self._total, frame=done, frames=total
            )
            self._callback((self._index + share) / self._total, message)


def _divider_limit(title_settings: Any) -> int | None:
    """Return only a real timeline cap; MagicMock/standalone callers remain uncapped."""
    value = getattr(title_settings, "max_dividers", None)
    return max(0, value) if isinstance(value, int) else None


def parse_clip_date(clip: AssemblyClip) -> date | None:
    """Parse the date from an AssemblyClip."""
    if not clip.date:
        return None
    try:
        for fmt in (
            "%Y-%m-%d",
            "%Y-%m-%dT%H:%M:%S",
            "%Y-%m-%d %H:%M:%S",
            "%B %d, %Y",
            "%b %d, %Y",
        ):
            try:
                return datetime.strptime(clip.date, fmt).date()
            except ValueError:
                continue
        return datetime.strptime(clip.date[:10], "%Y-%m-%d").date()
    except (ValueError, TypeError):
        logger.debug(f"Could not parse date: {clip.date}")
        return None


def detect_month_changes(clips: list[AssemblyClip]) -> list[tuple[int, int, int]]:
    """Detect month changes. Returns [(insert_index, month, year)]."""
    month_changes: list[tuple[int, int, int]] = []
    current_month: tuple[int, int] | None = None
    month_clip_counts: dict[tuple[int, int], int] = {}
    clips_with_dates = 0

    for i, clip in enumerate(clips):
        clip_date = parse_clip_date(clip)
        if clip_date is None:
            continue
        clips_with_dates += 1
        month_key = (clip_date.year, clip_date.month)
        month_clip_counts[month_key] = month_clip_counts.get(month_key, 0) + 1
        if current_month is None or month_key != current_month:
            month_changes.append((i, clip_date.month, clip_date.year))
            logger.debug(f"Month change at clip {i}: {current_month} -> {month_key}")
        current_month = month_key

    logger.info(f"Month detection: {len(month_changes)} changes in {clips_with_dates} clips")
    return month_changes


def detect_year_changes(clips: list[AssemblyClip]) -> list[tuple[int, int]]:
    """Detect year changes. Returns [(insert_index, year)]."""
    year_changes: list[tuple[int, int]] = []
    current_year: int | None = None

    for i, clip in enumerate(clips):
        clip_date = parse_clip_date(clip)
        if clip_date is None:
            continue
        if current_year is None or clip_date.year != current_year:
            year_changes.append((i, clip_date.year))
            if current_year is not None:
                logger.info(f"Year change detected at clip {i}: {current_year} -> {clip_date.year}")
            current_year = clip_date.year

    logger.info(f"Year detection: {len(year_changes)} year changes found")
    return year_changes


def clip_route_stop(clip: AssemblyClip, home: HomeArea | None = None) -> RouteStop:
    """A clip as the location-card rule reads it; one taken at home is nowhere on the route."""
    if home is not None and home.holds(clip.latitude, clip.longitude):
        return RouteStop(None, None, clip.location_name, parse_clip_date(clip))
    return RouteStop(clip.latitude, clip.longitude, clip.location_name, parse_clip_date(clip))


class TitleDividerPlanner:
    """Decides which divider cards a clip list gets, and interleaves them.

    One planner serves one memory: the generator that renders the cards and the
    title settings that cap and shape them are fixed for its whole life, so
    every method here only ever takes the clips it is dividing.
    """

    def __init__(self, generator: DividerCardGenerator, title_settings: Any) -> None:
        self._generator = generator
        self._title_settings = title_settings

    def generate_year_dividers(
        self,
        clips: list[AssemblyClip],
        progress_callback: Callable[[float, str], None] | None,
    ) -> dict[int, Path]:
        """Generate year divider screens. Returns {year: path}."""
        year_changes = detect_year_changes(clips)
        year_divider_paths: dict[int, Path] = {}
        if not year_changes:
            return year_divider_paths

        limit = _divider_limit(self._title_settings)
        # The opening block gets no card: the title card already names the year
        # a memory opens in, so a divider there would say it twice.
        planned_changes = year_changes if limit is None else year_changes[1 : limit + 1]
        years = list(dict.fromkeys(year for _, year in planned_changes))
        steps = CardProgress(progress_callback, Stage.RENDER_YEAR_CARD, len(years))
        for index, year in enumerate(years):
            steps.card(index)
            year_divider_paths[year] = self._generator.generate_year_divider(year).path
            logger.info(f"Generated year divider: {year}")
        return year_divider_paths

    def _needs_a_year_card(
        self,
        year: int,
        current_year: int | None,
        limit: int | None,
        available: dict[int, Path],
    ) -> bool:
        """Whether this clip begins a stretch whose year has to be named."""
        if year not in available:
            return False
        if current_year is not None:
            return year != current_year
        return limit is None

    def _year_card(self, year: int, path: Path) -> AssemblyClip:
        return AssemblyClip(
            path=path,
            duration=self._title_settings.month_divider_duration,
            date=None,
            asset_id=f"year_divider_{year}",
            is_title_screen=True,
        )

    def build_clips_with_year_dividers(
        self,
        clips: list[AssemblyClip],
        year_divider_paths: dict[int, Path],
    ) -> list[AssemblyClip]:
        """Interleave clips with year divider screens."""
        result: list[AssemblyClip] = []
        current_year: int | None = None
        inserted = 0
        limit = _divider_limit(self._title_settings)
        for clip in clips:
            clip_date = parse_clip_date(clip)
            if clip_date:
                room_left = limit is None or inserted < limit
                if room_left and self._needs_a_year_card(
                    clip_date.year, current_year, limit, year_divider_paths
                ):
                    result.append(
                        self._year_card(clip_date.year, year_divider_paths[clip_date.year])
                    )
                    inserted += 1
                current_year = clip_date.year
            result.append(clip)
        return result

    def generate_month_dividers(
        self,
        clips: list[AssemblyClip],
        progress_callback: Callable[[float, str], None] | None,
    ) -> dict[tuple[int, int], Path]:
        """Generate month divider screens. Returns {(year, month): path}."""
        month_changes = detect_month_changes(clips)
        month_divider_paths: dict[tuple[int, int], Path] = {}

        if not (self._title_settings.show_month_dividers and month_changes):
            return month_divider_paths

        included = getattr(self._title_settings, "included_month_dividers", None)
        if included is not None:
            # WHY: the budget already picked the heaviest months that fit (#2075);
            # render exactly those rather than re-deriving a positional slice here.
            planned_changes = [c for c in month_changes if (c[2], c[1]) in included]
        else:
            limit = _divider_limit(self._title_settings)
            planned_changes = month_changes if limit is None else month_changes[1 : limit + 1]

        keys = list(dict.fromkeys((year, month) for _, month, year in planned_changes))
        steps = CardProgress(progress_callback, Stage.RENDER_MONTH_CARD, len(keys))
        for index, (year, month) in enumerate(keys):
            steps.card(index)
            is_birthday = (
                self._title_settings.birthday_month is not None
                and month == self._title_settings.birthday_month
            )
            divider = self._generator.generate_month_divider(
                month, year, is_birthday_month=is_birthday
            )
            month_divider_paths[(year, month)] = divider.path
            logger.info(
                f"Generated month divider: {month}/{year}" + (" (birthday!)" if is_birthday else "")
            )
        return month_divider_paths

    def build_clips_with_dividers(
        self,
        clips: list[AssemblyClip],
        month_divider_paths: dict[tuple[int, int], Path],
    ) -> list[AssemblyClip]:
        """Interleave clips with month divider screens."""
        result: list[AssemblyClip] = []
        current_month: tuple[int, int] | None = None
        inserted = 0
        limit = _divider_limit(self._title_settings)

        for clip in clips:
            clip_date = parse_clip_date(clip)
            if clip_date:
                month_key = (clip_date.year, clip_date.month)
                # WHY: skip the first month divider — the intro title already
                # shows the month/year context. Only insert dividers when the
                # month CHANGES (not for the very first clip).
                if (
                    self._title_settings.show_month_dividers
                    and current_month is not None
                    and month_key != current_month
                    and month_key in month_divider_paths
                    and (limit is None or inserted < limit)
                ):
                    result.append(
                        AssemblyClip(
                            path=month_divider_paths[month_key],
                            duration=self._title_settings.month_divider_duration,
                            date=None,
                            asset_id=f"month_divider_{month_key[1]:02d}",
                            is_title_screen=True,
                        )
                    )
                    inserted += 1
                current_month = month_key
            result.append(clip)
        return result

    def make_location_card_clip(self, name: str, cache: dict[str, Path]) -> AssemblyClip:
        """A place's name on a plain card, for a film whose maps nobody may be asked for. A place
        seen twice keeps its first card."""
        from immich_memories.i18n_places import localise_place

        name = localise_place(name, getattr(self._title_settings, "locale", "en")) or name
        if name not in cache:
            card = self._generator.generate_location_card_screen(name)
            cache[name] = card.path
        return AssemblyClip(
            path=cache[name],
            duration=self._title_settings.month_divider_duration,
            date=None,
            asset_id=f"location_{name}",
            is_title_screen=True,
        )

    def make_location_move_clip(
        self,
        name: str,
        cache: dict[str, Path],
        came_from: tuple[float, float],
        destination: tuple[float, float],
        frame_progress: Callable[[int, int], None] | None = None,
        way: MapWay | None = None,
    ) -> AssemblyClip:
        """A location card that flies from `came_from` and holds on `name`.

        It lasts its own map move (6 to 8 s by distance, see MapMoveTiming), not the
        divider length: the seconds past a divider's are added on top of the film.
        """
        from immich_memories.i18n_places import localise_place

        name = localise_place(name, getattr(self._title_settings, "locale", "en")) or name
        seconds = map_move_timing_of(self._title_settings).seconds_between(came_from, destination)
        key = f"{name}|{came_from[0]:.3f},{came_from[1]:.3f}|{way.key if way else ''}"
        if key not in cache:
            card = self._generator.generate_location_move_screen(
                name, came_from, destination, seconds, frame_progress=frame_progress, way=way
            )
            cache[key] = card.path
        return AssemblyClip(
            path=cache[key],
            duration=seconds,
            date=None,
            asset_id=f"location_{name}",
            is_title_screen=True,
            shows_map=True,
        )

    def build_clips_with_location_dividers(
        self,
        clips: list[AssemblyClip],
        progress_callback: Callable[[float, str], None] | None,
    ) -> list[AssemblyClip]:
        """Insert a location card where the trip moves on (see `location_card_route`).

        A hop of more than 30 km to a different place, or a new town at most once a day,
        not the town the last card named. With map tiles allowed each card flies from
        the place the previous card named to its own.
        """
        result: list[AssemblyClip] = []
        location_card_cache: dict[str, Path] = {}
        map_moves = getattr(self._title_settings, "map_tiles", False) is True
        home = home_area(
            getattr(self._title_settings, "home_lat", None),
            getattr(self._title_settings, "home_lon", None),
            getattr(self._title_settings, "home_radius_km", None),
        )
        moves = location_card_moves(
            [clip_route_stop(clip, home) for clip in clips],
            _divider_limit(self._title_settings),
        )
        points = [
            (clip.latitude, clip.longitude)
            if move is not None and clip.latitude is not None and clip.longitude is not None
            else None
            for clip, move in zip(clips, moves, strict=True)
        ]
        steps = CardProgress(
            progress_callback,
            Stage.RENDER_LOCATION_CARD,
            sum(point is not None for point in points),
        )
        cards = 0
        recorded = self._title_settings.trip_way if map_moves else None
        for index, (clip, move, point) in enumerate(zip(clips, moves, points, strict=True)):
            if move is not None and point is not None:
                steps.card(cards)
                cards += 1
                name = clip.location_name or ""
                if map_moves:
                    # The place the last card named may be some shots back.
                    before = map(clip_facts, reversed(clips[:index]))
                    left = next(
                        (shot.taken_at for shot in before if shot.place == move.came_from), None
                    )
                    way = recorded and recorded.between(
                        left, move.came_from, clip_facts(clip).taken_at, point
                    )
                    card = self.make_location_move_clip(
                        name, location_card_cache, move.came_from, point, steps.frames, way
                    )
                else:
                    card = self.make_location_card_clip(name, location_card_cache)
                result.append(card)
                logger.info("Location card: %s, %.1fs", move.reason, card.duration)
            result.append(clip)
        return result

    def select_divider_strategy(
        self,
        clips: list[AssemblyClip],
        progress_callback: Callable[[float, str], None] | None,
        is_trip: bool,
    ) -> list[AssemblyClip]:
        """Select and apply the appropriate divider strategy for clips."""
        if is_trip and getattr(self._title_settings, "show_location_cards", True):
            return self.build_clips_with_location_dividers(clips, progress_callback)

        divider_mode = getattr(self._title_settings, "divider_mode", "month")
        if divider_mode == "year":
            year_divider_paths = self.generate_year_dividers(clips, progress_callback)
            return self.build_clips_with_year_dividers(clips, year_divider_paths)

        if divider_mode == "month" and self._title_settings.show_month_dividers:
            month_divider_paths = self.generate_month_dividers(clips, progress_callback)
            return self.build_clips_with_dividers(clips, month_divider_paths)

        return clips.copy()
