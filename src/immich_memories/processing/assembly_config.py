"""Assembly configuration types and constants.

Contains exception classes, enums, dataclasses, and constants
used across the assembly pipeline.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING

from immich_memories.analysis.facts.framing_target import PictureFaces
from immich_memories.ending_timing import ENDING_SECONDS
from immich_memories.processing.encoding_plan import EncodingPlan, HdrTransfer, OutputCodec
from immich_memories.processing.map_move_timing import MapMoveTiming, StillMapTiming
from immich_memories.processing.song_cues import SongCues

if TYPE_CHECKING:
    from collections.abc import Callable

    from immich_memories.generate_film_effects import DrawnEffects
    from immich_memories.processing.beat_cuts import DrawnUnits, StillLengths
    from immich_memories.processing.drawn_joins import DrawnJoin
    from immich_memories.processing.film_timeline import FilmTimeline, ShotTimes
    from immich_memories.processing.hardware import HWAccelCapabilities
    from immich_memories.processing.join_views import PicturePlace
    from immich_memories.processing.slot_timing import SlotTiming
    from immich_memories.processing.soft_look import SoftLook
    from immich_memories.processing.trip_opening import TripOpening
    from immich_memories.processing.unit_moments import UnitMoments
    from immich_memories.tracks.trip_way import TripWay

__all__ = [
    "AssemblyClip",
    "AssemblySettings",
    "TitleScreenSettings",
    "TransitionType",
    "transition_type",
    "get_rotation_filter",
    "standalone_assembly_encoding_plan",
]


def standalone_assembly_encoding_plan(crf: int = 23) -> EncodingPlan:
    """Return the explicit software H.264/SDR contract for standalone assembly."""
    return EncodingPlan(
        codec=OutputCodec.H264,
        encoder="libx264",
        encoder_args=("-preset", "medium", "-crf", str(crf)),
        target_transfer=HdrTransfer.NONE,
        tone_map_to_sdr=False,
        pixel_format="yuv420p",
        container="mp4",
        crf=crf,
    )


class TransitionType(StrEnum):
    """How the film joins its shots (`processing.join_policy`)."""

    CUT = "cut"
    CROSSFADE = "crossfade"
    # Joins read from the shots: cuts in a moment, fades between, dips at chapters.
    SMART = "smart"
    DIP = "dip"


def transition_type(value: str) -> TransitionType:
    """The mode a stored or requested transition names; the retired `none` is `cut`.

    The config and CLI warn about `none` before it gets here; a saved cut may still
    carry it.
    """
    return TransitionType.CUT if value == "none" else TransitionType(value)


@dataclass
class TitleScreenSettings:
    """Settings for title screens during assembly."""

    enabled: bool = True

    # Title screen content
    year: int | None = None
    month: int | None = None
    start_date: date | None = None
    end_date: date | None = None
    person_name: str | None = None
    birthday_age: int | None = None
    birthday_month: int | None = None  # Month of person's birthday (1-12) for celebration

    # Visual settings
    locale: str = "en"
    style_mode: str = "auto"  # "auto", "random", or specific style name
    style_seed: str | None = None  # which film it is, so "auto" keeps its style
    fade_color: str = "white"
    mood: str | None = None  # Video mood for style selection

    # Timing
    title_duration: float = 3.5
    month_divider_duration: float = 2.0
    ending_duration: float = ENDING_SECONDS
    # A trip map's flight and still hold (title_screens.map_move_*_seconds)
    map_move: MapMoveTiming = field(default_factory=MapMoveTiming)

    # Features
    show_month_dividers: bool = True
    month_divider_threshold: int = 2  # Minimum clips in a month to show divider
    divider_mode: str = "month"  # "none", "month", or "year"
    max_dividers: int | None = None  # Timeline-plan cap; None preserves standalone behavior
    # The exact (year, month) dividers the budget chose when it capped the eligible
    # set (the heaviest months, kept in order). None preserves standalone behavior:
    # the planner falls back to max_dividers' positional slice.
    included_month_dividers: frozenset[tuple[int, int]] | None = None
    show_ending_screen: bool = True
    use_first_name_only: bool = True  # Use only first name for titles
    animated_background: bool = True  # cards without a clip behind them: animate the background

    # LLM-generated title override (bypasses template generation)
    title_override: str | None = None
    subtitle_override: str | None = None
    # Which source the opening title came from: a TitleSource value.
    title_source: str = "fallback"

    # Trip map settings (used when memory_type == "trip")
    memory_type: str | None = None  # "trip" enables map intro + location cards
    # "north"/"south" from the home base: an exact-season window is titled by its season.
    hemisphere: str | None = None
    trip_locations: list[tuple[float, float]] | None = None  # (lat, lon) pairs for map pins
    # Pin labels, index-aligned with trip_locations; "" where unknown
    trip_location_names: list[str] = field(default_factory=list)
    # The opening map that shows the whole trip; None for one that lands on its first stop.
    trip_opening: TripOpening | None = None
    # When the places come on the opening map of a trip nobody said the home of.
    trip_still: StillMapTiming | None = None
    # What was recorded of the trip, for its maps. It says where a family was: never printed.
    trip_way: TripWay | None = field(default=None, repr=False)
    # Where the ground of maps is kept, None when nobody may be asked for it.
    map_ground: Path | None = field(default=None, repr=False)
    trip_title_text: str | None = None  # e.g. "TWO WEEKS IN SPAIN, SUMMER 2025"
    show_location_cards: bool = True  # Insert location cards between clips
    home_lat: float | None = None  # Homebase latitude — fly-over departure point
    home_lon: float | None = None  # Homebase longitude — fly-over departure point
    # Pictures this close to home are no stop of the map and get no location card; None
    # where the trip's pool holds no picture from home.
    home_radius_km: float | None = None
    # `network.map_tiles`. Off means no satellite tile is ever requested: the
    # trip opens on its title card and location cards keep the style's own
    # background. It defaults to off so a settings object built without the
    # config cannot reach a third-party host by omission.
    map_tiles: bool = False
    # Independent of the map flights and GPU title animation.
    cpu_title_motion: bool = True


@dataclass
class AssemblySettings:
    """Settings for video assembly."""

    encoding_plan: EncodingPlan
    transition: TransitionType = TransitionType.CROSSFADE
    transition_duration: float | None = None
    music_path: Path | None = None
    music_volume: float = 0.3
    # Stem-based ducking paths (from MusicGen/Demucs separation)
    # 2-stem mode (simpler):
    music_vocals_path: Path | None = None  # Vocals/melody stem (gets ducked during speech)
    music_accompaniment_path: Path | None = None  # Drums+bass stem (stays at full volume)
    # 4-stem mode (granular control):
    music_drums_path: Path | None = None  # Drums stem (duck least ~50%)
    music_bass_path: Path | None = None  # Bass stem (duck moderately)
    music_other_path: Path | None = None  # Other instruments stem
    add_date_overlay: bool = False
    add_place_overlay: bool = False
    # Resolution settings
    auto_resolution: bool = True  # Auto-detect resolution from clips
    target_resolution: tuple[int, int] | None = None  # Override resolution (width, height)
    # The film's frame rate, decided by the run on its prepared videos. Without one, the clips
    # that are asked about decide.
    frame_rate: int | None = None
    # Title screens
    title_screens: TitleScreenSettings | None = None
    # Recorded by the title inserter from the composed sequence: content, titles at
    # their regular cost, and the map time past it that goes on top of the film.
    film_timeline: FilmTimeline | None = None
    # Recorded by the assembly engine from the FINAL clip sequence (titles
    # included): timeline windows where a clip's own audio is music, so the
    # music phase can step the soundtrack aside (#466).
    music_mute_windows: list[tuple[float, float]] | None = None
    # Source second at the start of each prepared video file, before the assembly's seek.
    sound_origins: dict[str, float] = field(default_factory=dict)
    # Recorded there too: when each shot starts in the film and how long it holds.
    shot_times: ShotTimes = field(default_factory=dict)
    # Everything the film plays, in order, each with the join it leaves by (`film_parts`).
    film_parts: list[dict] = field(default_factory=list)
    # The film's music, made before the film is drawn: the second of each beat and the
    # beat's length. The engine moves each join onto a beat it can reach (#2473).
    beat_times: tuple[float, ...] = ()
    beat_period: float = 0.0
    # The bar lines the pass prefers among those beats (#3136).
    song_cues: SongCues = SongCues()
    # Draws a still again at the length the beat gave it, so its move stays whole. Given
    # by the run, which can render one; without it, stills keep their length.
    still_lengths: StillLengths | None = None
    # The same for a shared slot (#2468): every shot in it, its motion and its sound.
    slot_lengths: StillLengths | None = None
    # The same for a unit of the film's dynamic plan.
    unit_lengths: DrawnUnits | None = None
    # Recorded by the assembly engine: clips that decoded to no frame and left the
    # film, so the run's cut and its timeline can drop them too (#2824).
    undecodable_clips: list[AssemblyClip] = field(default_factory=list)
    # What plays in place of a clip that decodes to no frame: a Live Photo's own still
    # (#2679, #2827), or None to let it leave. Given by the run, which can render one.
    stand_in: Callable[[AssemblyClip], AssemblyClip | None] | None = None
    # Recorded by the assembly engine: the stills that played in a dead clip's slot,
    # by the clip's asset, so the run's cut lists them instead of the motion.
    stood_in: dict[str, AssemblyClip] = field(default_factory=dict)
    # Recorded the same way: the shots that played because their drawn unit gave no frame.
    undrawn: dict[str, tuple[AssemblyClip, ...]] = field(default_factory=dict)
    # What became of the film's dynamic plan, noted by the run that laid it out.
    drawn_effects: DrawnEffects | None = field(default=None, repr=False)
    # If provided, these override the automatic transition decisions:
    # one `join_policy` kind ("cut", "fade", "long_fade", "dip") per boundary
    predecided_transitions: list[str] | None = None
    # Audio loudness normalization (EBU R128)
    # Brings all clips to similar perceived loudness while preserving dynamics
    normalize_clip_audio: bool = True
    # The film's effects are on, and what is known of its shots' faces; None joins the shots
    # as a film without effects does.
    soft_look: SoftLook | None = None
    # Debug mode: preserve intermediate batch files for troubleshooting
    debug_preserve_intermediates: bool = False
    # Aspect ratio handling mode: "blur", "black_bars", "exclude"
    scale_mode: str = "blur"
    # Privacy/demo mode: blur video + mute speech for showcase videos
    privacy_mode: bool = False
    # Fallback resolution when auto_resolution is False and target_resolution is None
    # Set by the caller from config.output.resolution_tuple
    default_resolution: tuple[int, int] | None = None
    # Exact source intervals already inspected and extracted by the editorial route.
    # Titles may use their pixels but cannot consume part of the content interval.
    certified_content_intervals: dict[str, tuple[float, float]] = field(default_factory=dict)
    # Captions keep their configured language even when title cards are disabled.
    # None preserves the title-settings locale for standalone assembly callers.
    caption_locale: str | None = None
    # When the memory happened, offset included: stamped into the container so a
    # server reading the file agrees with what the upload says about it.
    captured_at: datetime | None = None
    # The hardware the assembly may decode its clips on (`hardware.gpu_decode`);
    # None decodes in software.
    decode_capabilities: HWAccelCapabilities | None = None
    # The hardware the film's encoder was chosen from, fallback pin included; None
    # when the caller built the plan itself.
    encode_capabilities: HWAccelCapabilities | None = None
    requested_duration: float | None = None
    # Unlike other editorial intervals, certified Live motion must play in full.
    certified_live_ids: frozenset[str] = frozenset()

    def note_sound_times(self, clips: list[AssemblyClip]) -> None:
        """Keep the original and film clocks together for the mixer, also on a worker.

        A title can trim more from the front. A shared screen or a drawn unit (such as a
        speed ramp) doesn't give us one video playing at its original speed.
        """
        for clip, part in zip(clips, self.film_parts, strict=True):
            origin = self.sound_origins.get(clip.asset_id)
            if origin is None or clip.cells or clip.moments or clip.has_music or clip.sound_off:
                continue
            start, held = self.shot_times[clip.asset_id]
            part["sound"] = (origin + clip.input_seek, start, held + clip.sound_tail)

    @property
    def effective_transition_duration(self) -> float:
        """An omitted fade uses the default; an explicit zero stays a cut."""
        return 0.5 if self.transition_duration is None else self.transition_duration


@dataclass
class AssemblyClip:
    """A clip ready for assembly."""

    path: Path
    duration: float
    date: str | None = None
    asset_id: str = ""
    # Rotation override: None = auto-detect, 0/90/180/270 = force rotation
    rotation_override: int | None = None
    # LLM analysis results for mood detection
    llm_emotion: str | None = None
    # Title screen flag - ensures fade transitions are used for this clip
    is_title_screen: bool = False
    # GPS location (used for trip location interstitials)
    latitude: float | None = None
    longitude: float | None = None
    location_name: str | None = None
    # The join into the next clip, as a `join_policy` kind; None lets the mode decide
    outgoing_transition: str | None = None
    # What that join is drawn as when its overlap isn't simply faded (`drawn_joins`)
    drawn_join: DrawnJoin | None = None
    # How the clip before goes into this one, when this one says so itself: a route map
    entered_by: DrawnJoin | None = None
    # Photo clip flag — True when this clip was generated from a still image
    is_photo: bool = False
    # Where a photo's picture is on its frames, for a join that uses a part of it.
    place: PicturePlace | None = None
    # The still carried an HDR gain map (Apple HEIC, UltraHDR JPEG); a plain JPEG did not.
    gain_map_hdr: bool = False
    # When the picture was taken, RFC 3339 on its own clock: `smart` joins read it
    captured_at: str | None = None
    # Seek offset: skip this many seconds from the start (used for title trim)
    input_seek: float = 0.0
    # Source audio contains music (PANNs 'music'/'singing'); the added
    # soundtrack steps aside over this clip's window (#466).
    has_music: bool = False
    # Its picture plays, its own sound doesn't: music an app put under an edited export.
    sound_off: bool = False
    # None uses the original EXIF place; "" explicitly hides a familiar place.
    # Kept separate so maps retain their real location names and coordinates.
    caption_location_name: str | None = None
    # It plays in a passage about one subject, among shots of other days: no day is written on it,
    # nor its place unless the whole passage has the same one.
    undated: bool = False
    unplaced: bool = False
    # Immich's faces on the source and which belong to the film's subjects; the
    # music reads a crowded film off them.
    known_faces: PictureFaces = PictureFaces()
    # A video's sound kept a little beyond its window, and its speech as (start, end)
    # seconds on that sound's clock: where a J or L cut may move its sound (#2474).
    speech: tuple[tuple[float, float], ...] = ()
    sound_margins: Path | None = None
    # Seconds of its own sound that run on past `duration`, under the ending that took them.
    sound_tail: float = 0.0
    # Seconds of picture the segment holds past `duration`, which a join may grow into
    # to land on the music's beat (#2473); the selected window itself never shrinks.
    tail_reach: float = 0.0
    # The same before `input_seek`, for a drawn join that shows the shot before its cut.
    head_reach: float = 0.0
    # The shots that share this one's canvas, side by side or stacked (#2468), in the
    # film's order; empty for a shot on its own.
    cells: tuple[AssemblyClip, ...] = ()
    # When a shared slot's cells come in, hold and leave: its caption shows only while they
    # hold, and the beat draws it again from this at its new length.
    slot_timing: SlotTiming | None = None
    # From when to when, in the clip's seconds, its caption is true of all that is on screen;
    # None for all of it. A group of pictures names the place and day of one of them.
    caption_shows: tuple[float, float] | None = None
    # A drawn unit of the film's dynamic plan: when its pictures come in and leave.
    moments: UnitMoments | None = None
    # The prepared shots a drawn unit stands for; they play when its file turns out broken.
    instead: tuple[AssemblyClip, ...] = ()
    # Its file is one picture held for its length. A unit that takes long to draw is drawn once,
    # when the beat has settled how long it lasts (`beat_layout.drawn_in_full`).
    sketch: bool = False
    # It shows only pictures the cut doesn't have: no shot of it, no date or place to caption.
    extra: bool = False
    # A card that is a map: the trip's opening, or the way to the next place.
    shows_map: bool = False


def get_rotation_filter(rotation: int) -> str:
    """Get FFmpeg filter string for rotation.

    Args:
        rotation: Rotation in degrees (0, 90, 180, 270).

    Returns:
        FFmpeg filter string (e.g., "transpose=1" for 90° clockwise).
    """
    return {
        90: "transpose=1",  # 90° clockwise
        180: "hflip,vflip",  # 180° rotation
        270: "transpose=2",  # 90° counter-clockwise (270° clockwise)
    }.get(rotation, "")
