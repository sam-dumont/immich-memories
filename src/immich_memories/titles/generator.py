"""Main title screen generation logic.

Orchestrates creation of opening title screens, month divider screens,
and ending screens via composed services (RenderingService, EndingService,
TripService).
"""

from __future__ import annotations

import logging
import random
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Literal

import numpy as np

from immich_memories.ending_timing import ENDING_SECONDS
from immich_memories.processing.encoding_plan import EncodingPlan, HdrTransfer
from immich_memories.processing.map_move_timing import MapMoveTiming
from immich_memories.processing.soft_look import BLUR

if TYPE_CHECKING:
    from immich_memories.processing.card_joins import StandingWords
    from immich_memories.processing.map_move_timing import StillMapTiming
    from immich_memories.processing.trip_opening import TripOpening
    from immich_memories.titles.map_way import MapWay, Told

from .cpu_video import create_title_video as create_cpu_title_video
from .cpu_video import in_one_size, standing_words
from .encoding import (  # noqa: F401
    ORIENTATION_RESOLUTIONS,
    WORDS_NITS,
    get_resolution_for_orientation,
    standalone_title_encoding_plan,
    words_nits,
)
from .ending_service import EndingService
from .map_colours import NO_NAME_GROUND
from .rendering_service import RenderingService
from .styles import TitleStyle, get_random_style, get_style_for_mood
from .text_builder import (
    SelectionType,
    TitleInfo,
    generate_month_divider_text,
    generate_title,
    infer_selection_type,
)
from .trip_service import TripService, location_card_stem

logger = logging.getLogger(__name__)


@dataclass
class TitleScreenConfig:
    """Configuration for title screen generation."""

    enabled: bool = True

    # Timing
    title_duration: float = 3.5  # seconds
    month_divider_duration: float = 2.0
    ending_duration: float = ENDING_SECONDS
    # A trip map's flight and still hold (the intro and every location card)
    map_move: MapMoveTiming = field(default_factory=MapMoveTiming)

    # Localization
    locale: str = "en"

    # Visual style
    style_mode: str = "auto"  # "auto", "random", or specific style name
    # Which film it is: "auto" picks the same style for it on every render. None picks anew.
    style_seed: str | None = None
    fade_color: str = "white"
    animated_background: bool = True  # Enable animated backgrounds by default
    # Where the ground of maps is kept, None when nobody may be asked for it.
    map_ground: Path | None = field(default=None, repr=False)

    # Performance
    use_gpu_rendering: bool = True  # Use the GPU kernels when available

    # LLM-generated title override (bypasses template generation)
    title_override: str | None = None
    subtitle_override: str | None = None

    # The memory type, for the ones whose dates cannot reveal them.
    memory_type: str | None = None

    # The home's hemisphere, so a window that is exactly a season is named by it.
    hemisphere: str | None = None

    # Month dividers
    show_month_dividers: bool = True
    month_divider_threshold: int = 2  # Minimum clips to show month divider

    # Output orientation and resolution
    orientation: str = "landscape"  # "landscape", "portrait", or "square"
    resolution: str = "1080p"  # "720p", "1080p", or "4k"
    fps: float = 30.0  # Matched to assembly target fps by caller; 30 is safe default

    # Exact pixel overrides — bypass tier-based lookup when set (fixes #188)
    resolution_width: int | None = None
    resolution_height: int | None = None

    # Immutable codec/HDR/container contract shared with final assembly.
    encoding_plan: EncodingPlan = field(default_factory=standalone_title_encoding_plan)

    @property
    def hdr(self) -> bool:
        """Whether title frames must be rendered in HDR."""
        return self.encoding_plan.hdr

    @property
    def over_pictures(self) -> bool:
        """Whether the film goes in and out of its cards through its pictures, not a colour."""
        return self.fade_color == BLUR

    @property
    def output_suffix(self) -> str:
        """Container suffix required for concat-compatible title clips."""
        return f".{self.encoding_plan.container}"

    @property
    def output_resolution(self) -> tuple[int, int]:
        """Get the output resolution based on orientation and resolution settings."""
        if self.resolution_width is not None and self.resolution_height is not None:
            return (self.resolution_width, self.resolution_height)
        return get_resolution_for_orientation(self.orientation, self.resolution)


@dataclass
class GeneratedScreen:
    """Result of generating a title screen."""

    path: Path
    duration: float
    screen_type: str  # "title", "month_divider", "ending"
    # What it says, for the joins on either side of a card over the film's own pictures.
    words: StandingWords | None = None


@dataclass(frozen=True)
class CardWords:
    """What a month, year or place card says and how its words look, whatever is behind them."""

    title: str
    subtitle: str | None
    style: TitleStyle
    stem: str
    screen_type: str


class TitleScreenGenerator:
    """Generates title screens, month dividers, and ending screens.

    Composes 3 services via constructor injection:
    - RenderingService: GPU/CPU renderer selection and video creation
    - EndingService: solid-color ending video generation
    - TripService: trip map screens and location cards

    Attributes:
        config: TitleScreenConfig with timing, resolution, and style settings.
        style: TitleStyle defining colors, fonts, and animation.
        output_dir: Directory where generated videos are saved.
    """

    def __init__(
        self,
        config: TitleScreenConfig | None = None,
        style: TitleStyle | None = None,
        mood: str | None = None,
        output_dir: Path | None = None,
    ):
        self.config = config or TitleScreenConfig()
        self.output_dir = output_dir or Path.cwd() / "title_screens"
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self._mood = mood  # Store mood for logging

        # Determine style
        self._init_style(style)

        # Compose services
        self._rendering = RenderingService(self.config)
        self._ending = EndingService(self.style)
        self._trip = TripService(self.config, self._rendering, self.output_dir)

    def _init_style(self, style: TitleStyle | None) -> None:
        """Initialize the visual style based on config and mood."""
        rng = random.Random(self.config.style_seed)
        if style is not None:
            self.style = style
            logger.info(f"Using provided style: {self.style.name}")
        elif self.config.style_mode == "auto" and self._mood:
            self.style = get_style_for_mood(self._mood, rng=rng)
            logger.info(f"Using mood-based style: {self.style.name} (mood: {self._mood})")
        elif self.config.style_mode == "random":
            self.style = get_random_style()
            logger.info(f"Using random style: {self.style.name}")
        elif self.config.style_mode not in ("auto", "random"):
            from .styles import PRESET_STYLES

            self.style = PRESET_STYLES.get(self.config.style_mode, get_random_style())
            logger.info(f"Using named style: {self.style.name}")
        else:
            self.style = get_random_style(rng)
            logger.info(f"Using default random style: {self.style.name}")

    def generate_title_screen(
        self,
        *,
        year: int | None = None,
        month: int | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        person_name: str | None = None,
        birthday_age: int | None = None,
        selection_type: SelectionType | None = None,
        content_clip_path: Path | None = None,
        content_continues: bool = True,
        backdrop: Callable[[], Iterator[np.ndarray]] | None = None,
        frame_progress: Callable[[int, int], None] | None = None,
    ) -> GeneratedScreen:
        """Generate the opening title screen.

        `content_continues` says the first clip resumes after the content
        clip's last frame (the title borrowed it) rather than replaying it. `backdrop` is the blur of
        the first shot, frame by frame: the title then lies over it, drawn as the cards are.
        """
        if selection_type is None:
            selection_type = infer_selection_type(
                year=year,
                month=month,
                start_date=start_date,
                end_date=end_date,
                birthday_age=birthday_age,
                memory_type=self.config.memory_type,
            )

        # Use LLM-generated title if available
        if self.config.title_override:
            title_info = TitleInfo(
                main_title=self.config.title_override,
                subtitle=self.config.subtitle_override or "",
                selection_type=selection_type or SelectionType.CALENDAR_YEAR,
            )
        else:
            title_info = generate_title(
                selection_type,
                year=year,
                month=month,
                start_date=start_date,
                end_date=end_date,
                person_name=person_name,
                birthday_age=birthday_age,
                locale=self.config.locale,
                hemisphere=self.config.hemisphere,
            )

        self._log_title_generation(
            selection_type,
            year,
            month,
            start_date,
            end_date,
            person_name,
            birthday_age,
            title_info,
        )

        width, height = self.config.output_resolution
        output_path = self.output_dir / f"title_screen{self.config.output_suffix}"
        if backdrop is not None and self.style.background_type == "content_backed":
            words = CardWords(
                title_info.main_title, title_info.subtitle, self.style, "title_screen", "title"
            )
            return self._over_pictures(words, backdrop, self.config.title_duration, opening=True)

        # Pass clip path for slow-mo content-backed background
        clip_for_bg = None
        if content_clip_path and self.style.background_type == "content_backed":
            clip_for_bg = content_clip_path
            logger.info(f"Using slow-mo content background from {content_clip_path.name}")

        self._rendering.create_title_video(
            title=title_info.main_title,
            subtitle=title_info.subtitle,
            style=self.style,
            output_path=output_path,
            width=width,
            height=height,
            duration=self.config.title_duration,
            fps=self.config.fps,
            animated_background=self.config.animated_background,
            fade_from_white=not self.config.over_pictures,
            content_clip_path=clip_for_bg,
            content_continues=content_continues,
            frame_progress=frame_progress,
        )

        renderer_type = "GPU" if self._rendering.use_gpu else "CPU (PIL)"
        logger.info(f"Title screen generated [{renderer_type}]: {output_path}")

        return GeneratedScreen(
            path=output_path,
            duration=self.config.title_duration,
            screen_type="title",
        )

    def _log_title_generation(
        self,
        selection_type,
        year,
        month,
        start_date,
        end_date,
        person_name,
        birthday_age,
        title_info,
    ) -> None:
        """Log title screen inputs, generated text, and rendering config."""
        logger.debug("=" * 60)
        logger.debug("TITLE SCREEN GENERATION")
        logger.debug("=" * 60)
        logger.debug(f"  Selection type: {selection_type.value}")
        if year:
            logger.debug(f"  Year: {year}")
        if month:
            logger.debug(f"  Month: {month}")
        if start_date:
            logger.debug(f"  Start date: {start_date}")
        if end_date:
            logger.debug(f"  End date: {end_date}")
        # WHY presence and lengths only: logs get pasted into bug reports, and a
        # person title carries the name and age in its text as well as its inputs.
        if person_name:
            logger.debug("  Person name: (set)")
        if birthday_age:
            logger.debug("  Birthday age: (set)")
        logger.debug("-" * 40)
        logger.debug(f"  Main title: {len(title_info.main_title)} characters")
        if title_info.subtitle:
            logger.debug(f"  Subtitle: {len(title_info.subtitle)} characters")
        else:
            logger.debug("  Subtitle: (none)")
        logger.debug("-" * 40)
        logger.debug(f"  Style: {self.style.name}")
        logger.debug(f"  Font: {self.style.font_family} ({self.style.font_weight})")
        logger.debug(f"  Animation: {self.style.animation_preset}")
        logger.debug(f"  Background: {self.style.background_type}")
        if self._mood:
            logger.debug(f"  Mood: {self._mood}")
        width, height = self.config.output_resolution
        logger.debug("-" * 40)
        logger.debug(f"  Resolution: {width}x{height}")
        logger.debug(f"  FPS: {self.config.fps}")
        logger.debug(f"  Duration: {self.config.title_duration}s")
        logger.debug(f"  Animated background: {self.config.animated_background}")
        logger.debug("=" * 60)

    def _card_style(self, kind: str, weight: Literal["light", "medium"], preset: str) -> TitleStyle:
        return TitleStyle(
            name=f"{self.style.name}_{kind}",
            font_family=self.style.font_family,
            font_weight=weight,
            title_size_ratio=0.10,
            text_color=self.style.text_color,
            background_type=self.style.background_type,
            background_colors=self.style.background_colors,
            animation_preset=preset,
            use_line_accent=False,
        )

    def month_words(
        self, month: int, year: int | None = None, is_birthday_month: bool = False
    ) -> CardWords:
        """What a month card says, with its balloons in the month of the birthday."""
        month_text = generate_month_divider_text(month, year=year, locale=self.config.locale)
        if is_birthday_month:
            logger.info(f"Adding birthday celebration to month divider: {month_text}")
        return CardWords(
            month_text,
            "\U0001f382 \U0001f388 \U0001f389" if is_birthday_month else None,
            self._card_style(
                "divider", "medium", "bounce_in" if is_birthday_month else "slow_fade"
            ),
            f"month_divider_{month:02d}",
            "month_divider",
        )

    def year_words(self, year: int) -> CardWords:
        """What a year card says."""
        style = self._card_style("year_divider", "light", "slow_fade")
        return CardWords(str(year), None, style, f"year_divider_{year}", "year_divider")

    def location_words(self, location_name: str) -> CardWords:
        """What a place card says."""
        style = self._card_style("location", "medium", "slow_fade")
        return CardWords(
            location_name, None, style, location_card_stem(location_name), "location_card"
        )

    def in_one_size(self, cards: Sequence[CardWords]) -> list[CardWords]:
        """The cards with letters of one size, the one that fits the longest of them."""
        titles = [(words.title, words.style) for words in cards]
        styles = in_one_size(titles, self.config.output_resolution)
        return [replace(card, style=style) for card, style in zip(cards, styles, strict=True)]

    def generate_picture_card(
        self, words: CardWords, backdrop: Callable[[], Iterator[np.ndarray]]
    ) -> GeneratedScreen:
        """A card over the blur of the shots beside it: its frames, small and in the film's
        transfer. Drawn the same way on every machine."""
        return self._over_pictures(words, backdrop, self.config.month_divider_duration)

    def _over_pictures(
        self,
        words: CardWords,
        backdrop: Callable[[], Iterator[np.ndarray]],
        duration: float,
        *,
        opening: bool = False,
    ) -> GeneratedScreen:
        width, height = self.config.output_resolution
        plan = self.config.encoding_plan
        style = replace(words.style, text_color="#FFFFFF")
        transfer = plan.target_transfer if plan.hdr else HdrTransfer.NONE
        size = (width, height)
        lettering = partial(
            standing_words, words.title, words.subtitle, style, size, transfer=transfer
        )
        plate, nits = lettering(), WORDS_NITS
        if transfer is not HdrTransfer.NONE:
            # One value for the whole card: nothing changes while it is read.
            nits = words_nits(plate.light_behind(backdrop(), size, transfer.value))
        if nits > WORDS_NITS:
            plate = lettering(nits=nits)
        path = create_cpu_title_video(
            title=words.title,
            subtitle=words.subtitle,
            style=style,
            output_path=self.output_dir / f"{words.stem}{self.config.output_suffix}",
            width=width,
            height=height,
            duration=duration,
            fps=self.config.fps,
            backdrop=backdrop,
            opening=opening,
            encoding_plan=plan,
            frame_transfer=plan.target_transfer,
            nits=nits,
        )
        return GeneratedScreen(path, duration, words.screen_type, plate)

    def generate_month_divider(
        self,
        month: int,
        year: int | None = None,
        is_birthday_month: bool = False,
    ) -> GeneratedScreen:
        """Generate a month divider screen."""
        words = self.month_words(month, year, is_birthday_month)
        output_path = self.output_dir / f"{words.stem}{self.config.output_suffix}"
        width, height = self.config.output_resolution

        self._rendering.create_title_video(
            title=words.title,
            subtitle=words.subtitle,
            style=words.style,
            output_path=output_path,
            width=width,
            height=height,
            duration=self.config.month_divider_duration,
            fps=self.config.fps,
            animated_background=self.config.animated_background,
            is_birthday=is_birthday_month,
        )

        logger.info(f"Generated month divider: {words.title}")

        return GeneratedScreen(
            path=output_path,
            duration=self.config.month_divider_duration,
            screen_type="month_divider",
        )

    def generate_year_divider(
        self,
        year: int,
    ) -> GeneratedScreen:
        """Generate a year divider screen."""
        words = self.year_words(year)
        output_path = self.output_dir / f"{words.stem}{self.config.output_suffix}"
        width, height = self.config.output_resolution

        self._rendering.create_title_video(
            title=words.title,
            subtitle=None,
            style=words.style,
            output_path=output_path,
            width=width,
            height=height,
            duration=self.config.month_divider_duration,
            fps=self.config.fps,
            animated_background=self.config.animated_background,
        )

        logger.info(f"Generated year divider: {words.title}")

        return GeneratedScreen(
            path=output_path,
            duration=self.config.month_divider_duration,
            screen_type="year_divider",
        )

    def generate_ending_screen(
        self,
        _dominant_color: tuple[int, int, int] | None = None,
        content_clip_path: Path | None = None,
        frame_progress: Callable[[int, int], None] | None = None,
    ) -> GeneratedScreen:
        """The ending: the last picture plays on, softens and goes to the fade colour.

        `content_clip_path` is the end the last clip gave it; without one, a plain
        background fades instead.
        """
        output_path = self.output_dir / f"ending_screen{self.config.output_suffix}"
        width, height = self.config.output_resolution

        if content_clip_path and self.config.over_pictures:
            self._ending_over_its_picture(content_clip_path, output_path)
        elif content_clip_path and (self.config.encoding_plan.hdr or not self._rendering.use_gpu):
            self._ending.create_from_clip(
                clip_path=content_clip_path,
                output_path=output_path,
                fade_color=self.config.fade_color,
                width=width,
                height=height,
                duration=self.config.ending_duration,
                fps=self.config.fps,
                encoding_plan=self.config.encoding_plan,
            )
        elif content_clip_path:
            self._rendering.create_title_video(
                title="",
                subtitle=None,
                style=self.style,
                output_path=output_path,
                width=width,
                height=height,
                duration=self.config.ending_duration,
                fps=self.config.fps,
                animated_background=False,
                fade_to_white=True,
                content_clip_path=content_clip_path,
                is_ending=True,
                frame_progress=frame_progress,
            )
        else:
            self._plain_ending(output_path)

        logger.info("Generated ending screen")

        return GeneratedScreen(
            path=output_path,
            duration=self.config.ending_duration,
            screen_type="ending",
        )

    def _ending_over_its_picture(self, clip_path: Path, output_path: Path) -> None:
        """The last picture going out of focus, or the plain ending when it can't be drawn."""
        width, height = self.config.output_resolution
        try:
            self._ending.create_from_clip(
                clip_path=clip_path,
                output_path=output_path,
                fade_color=self.config.fade_color,
                width=width,
                height=height,
                duration=self.config.ending_duration,
                fps=self.config.fps,
                encoding_plan=self.config.encoding_plan,
            )
        except Exception as exc:  # WHY: an effect that can't be drawn must not cost the film
            logger.warning(
                "The ending over the last picture could not be drawn; a plain one stands in: %s",
                exc,
            )
            self._plain_ending(output_path)

    def _plain_ending(self, output_path: Path) -> None:
        width, height = self.config.output_resolution
        self._ending.create_ending_video(
            output_path=output_path,
            fade_to_color=(0, 0, 0) if self.config.fade_color == "black" else (255, 255, 255),
            width=width,
            height=height,
            duration=self.config.ending_duration,
            fps=self.config.fps,
            encoding_plan=self.config.encoding_plan,
        )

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
        """Generate a trip map overview screen (delegates to TripService)."""
        return self._trip.generate_trip_map_screen(
            locations=locations,
            title_text=title_text,
            subtitle_text=subtitle_text,
            home_lat=home_lat,
            home_lon=home_lon,
            location_names=location_names,
            frame_progress=frame_progress,
            way=way,
            opening=opening,
            told=told,
            still=still,
        )

    def generate_location_move_screen(
        self,
        location_name: str,
        came_from: tuple[float, float],
        destination: tuple[float, float],
        seconds: float,
        frame_progress: Callable[[int, int], None] | None = None,
        way: MapWay | None = None,
    ) -> GeneratedScreen:
        """A location card on the satellite map: the flight from the last place, then its name."""
        return self._trip.generate_location_move(
            location_name, came_from, destination, seconds, frame_progress, way
        )

    def generate_location_card_screen(self, location_name: str) -> GeneratedScreen:
        """A place's name on a plain dark card, for a film without maps, by the same title
        pipeline as a month's."""
        width, height = self.config.output_resolution
        ground = np.array(NO_NAME_GROUND, np.float32) / 255.0
        bg_array = np.tile(ground, (height, width, 1))

        words = self.location_words(location_name)
        output_path = self.output_dir / f"{words.stem}{self.config.output_suffix}"

        self._rendering.create_title_video(
            title=words.title,
            subtitle=None,
            style=words.style,
            output_path=output_path,
            width=width,
            height=height,
            duration=self.config.month_divider_duration,
            fps=self.config.fps,
            animated_background=self.config.animated_background,
            fade_from_white=not self.config.over_pictures,
            background_image=bg_array,
        )

        logger.info("Location card generated")
        return GeneratedScreen(
            path=output_path,
            duration=self.config.month_divider_duration,
            screen_type="location_card",
        )
