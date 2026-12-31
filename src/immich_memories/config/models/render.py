"""Configuration models for what the finished video looks like.

Transitions and aspect handling, the encode target, title screens, and how a
still photograph becomes a moving clip.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import ClassVar, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, field_serializer, field_validator, model_validator

from immich_memories.ending_timing import ENDING_SECONDS, SHORTEST_ENDING_SECONDS
from immich_memories.processing.encoding_plan import HdrMode

TitleStyleMode = Literal[
    "auto",
    "random",
    "modern_warm",
    "elegant_minimal",
    "vintage_charm",
    "playful_bright",
    "soft_romantic",
]

logger = logging.getLogger(__name__)


# The assembler fills an aspect mismatch two ways and no more: a blurred, zoomed
# copy of the frame behind the sharp one, or black bars. `smart_crop` and `fill`
# both silently rendered as black bars because no crop path exists for video.
# `fill` keeps that rendering under its real name; `smart_crop` moves to blur,
# which is what someone asking to keep faces in frame was actually after.
_LEGACY_SCALE_MODES = {"smart_crop": "blur", "fill": "fit"}

# The looks a film can take where a picture's shape differs from the canvas
# (`photos.photo_looks`). `crop` and `auto` are new names on purpose: `fill` and
# `smart_crop` above already mean something else to the configs that carry them.
ScaleMode = Literal["blur", "fit", "faces", "crop", "auto"]

# How the film joins its shots (`processing.join_policy`). `none` always rendered
# exactly as `cut`; it keeps loading, with a warning, until the next major release.
# `blur` is no colour: cards lie over the pictures beside them and nothing fades to a colour.
FadeColor = Literal["blur", "white", "black"]
TransitionMode = Literal["smart", "crossfade", "cut", "dip"]
_LEGACY_TRANSITIONS = {"none": "cut"}


def is_loopback_host(hostname: str) -> bool:
    """Whether a worker hostname is this machine, where cleartext stays local."""
    import ipaddress

    if hostname == "localhost" or hostname.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(hostname).is_loopback
    except ValueError:
        return False


def normalize_scale_mode(value: str) -> str:
    """Map a retired scale mode onto an implemented one, saying so."""
    replacement = _LEGACY_SCALE_MODES.get(value)
    if replacement is None:
        return value
    logger.warning(
        "scale_mode '%s' no longer exists — no crop path was ever implemented for "
        "video, so it rendered as black bars. Using '%s'.",
        value,
        replacement,
    )
    return replacement


def normalize_transition(value: str) -> str:
    """Map the retired `none` onto `cut`, which it always rendered as, saying so."""
    replacement = _LEGACY_TRANSITIONS.get(value)
    if replacement is None:
        return value
    logger.warning(
        "transition '%s' is deprecated and renders exactly as '%s'; use '%s'. "
        "It stops loading at the next major release.",
        value,
        replacement,
        replacement,
    )
    return replacement


def video_fill(look: str) -> str:
    """The fill a video takes under a look: videos have no crop, so a photo's crop keeps the blur."""
    return "fit" if look == "fit" else "blur"


class DefaultsConfig(BaseModel):
    """Default settings for video generation."""

    scale_mode: ScaleMode = Field(
        default="blur",
        description=(
            "How a picture of another shape meets the canvas: 'blur' background, 'fit' "
            "(black bars), 'faces' (a photo fills the screen around the people in it, with light "
            "bands where that would lose somebody), 'crop' (a photo fills the frame, cut around its faces) or 'auto' "
            "(crop a photo with faces, blur the rest). Videos keep the blur under faces, crop and auto. "
            "With nothing chosen, a film with effects takes faces and any other blur"
        ),
    )
    transition: TransitionMode = Field(
        default="smart",
        description=(
            "How shots join: 'smart' (a cut inside one moment, a fade between moments, a "
            "longer fade when the day changes, a dip to the fade colour around dividers and "
            "location cards), 'crossfade', 'cut' or 'dip' (every join dips to the fade colour). "
            "With nothing written here and effects on, shots cut straight"
        ),
    )
    transition_duration: float = Field(default=0.5, ge=0, le=2.0)
    sharing: Literal["just-us", "family", "shareable"] = Field(
        default="family",
        description=(
            "Who a film is for: 'just-us' (the household, private moments included), "
            "'family' (the default) or 'shareable' (anyone: only pictures nothing held)"
        ),
    )
    add_date: bool = Field(
        default=True,
        description=(
            "Caption each clip with its date, on every surface (web, CLI, automation); "
            "--no-add-date or the render panel turns it off for one film"
        ),
    )
    add_place: bool = Field(
        default=True,
        description=(
            "Caption each clip with its place, on every surface; --no-add-place or the render "
            "panel turns it off for one film. Privacy mode never shows a place"
        ),
    )

    @field_validator("scale_mode", mode="before")
    @classmethod
    def map_legacy_scale_mode(cls, v: str) -> str:
        """Keep configs written against the retired modes loading."""
        return normalize_scale_mode(v) if isinstance(v, str) else v

    @field_validator("transition", mode="before")
    @classmethod
    def map_legacy_transition(cls, v: str) -> str:
        """Keep configs that say `none` loading, as the `cut` they always were."""
        return normalize_transition(v) if isinstance(v, str) else v


class OutputConfig(BaseModel):
    """Output settings."""

    directory: str = Field(default="~/Videos/Memories")
    format: Literal["mp4", "mov"] = "mp4"
    resolution: Literal["720p", "1080p", "4k"] = "1080p"
    orientation: Literal["auto", "landscape", "portrait", "square"] = "auto"
    codec: Literal["h264", "h265", "prores"] = "h264"
    codec_policy: Literal["prefer_hardware", "strict"] = "prefer_hardware"
    hdr_mode: HdrMode = HdrMode.AUTO
    quality: Literal["high", "balanced", "fast"] = "balanced"
    # Shared threshold for the output and cache volumes: below it, a run warns;
    # unable to fit the estimated film at all, it stops before rendering.
    # One number for both because they are usually the same disk, and a
    # container/NAS deployment is exactly the case a single sane default
    # should protect without asking for a second setting.
    min_free_space_gb: float = Field(
        default=5.0, ge=0.5, le=1000, description="Warn/stop below this much free disk space"
    )
    crf: int | None = Field(default=None, ge=0, le=51)

    @field_serializer("hdr_mode")
    def serialize_hdr_mode(self, value: HdrMode) -> str:
        """Serialize the HDR policy as a portable YAML/JSON string."""
        return value.value

    @field_validator("quality", mode="before")
    @classmethod
    def map_legacy_quality(cls, v: str) -> str:
        """Keep configs written against the retired quality names loading.

        `medium` was simply the old name for balanced. `low` was a genuinely
        lower target that banded on gradients; it resolves to `fast`, which
        keeps the balanced picture and buys its speed from the encoder preset.
        """
        return {"medium": "balanced", "low": "fast"}.get(v, v)

    def with_quality(self, quality: str) -> OutputConfig:
        """This output with a `--quality` word applied, the preset deciding the CRF again.

        Validated, so the CLI's `medium` and `low` land on the tier they mean
        (`balanced`, `fast`); a plain assignment would keep the raw word, and
        `low` would then encode at the balanced effort instead of the fast one.
        """
        return self.model_validate(self.model_dump() | {"quality": quality, "crf": None})

    @property
    def effective_crf(self) -> int:
        """CRF derived from quality preset, or explicit override if set."""
        if self.crf is not None:
            return self.crf
        from immich_memories.processing.hdr_utilities import quality_to_crf

        return quality_to_crf(self.quality)

    @property
    def output_path(self) -> Path:
        """Get the expanded output directory path."""
        return Path(self.directory).expanduser()

    @property
    def resolution_tuple(self) -> tuple[int, int]:
        """Get resolution as (width, height) tuple for landscape orientation."""
        resolutions = {
            "720p": (1280, 720),
            "1080p": (1920, 1080),
            "4k": (3840, 2160),
        }
        return resolutions[self.resolution]


class RenderWorkerConfig(BaseModel):
    """An explicitly trusted worker that receives the selected cut and Immich key."""

    ENV_REFERENCE_FIELDS: ClassVar[frozenset[str]] = frozenset({"worker_base_url", "worker_token"})

    worker_base_url: str = Field(
        default="", description="Trusted render worker URL; blank renders on this machine"
    )
    worker_token: str = Field(default="", repr=False, description="Worker bearer token")
    allow_insecure_http: bool = Field(
        default=False,
        description=(
            "Explicitly accept a non-loopback cleartext HTTP worker; the render request "
            "carries the Immich API key, so plain HTTP is only appropriate on a private "
            "network the operator treats as trusted"
        ),
    )
    timeout_seconds: float = Field(default=3600, gt=0, le=86400)
    fallback_to_local: bool = Field(
        default=False, description="Render the same cut locally if the worker fails"
    )

    @property
    def enabled(self) -> bool:
        return bool(self.worker_base_url)

    @field_validator("worker_base_url")
    @classmethod
    def validate_endpoint(cls, value: str) -> str:
        """Keep credentials out of URLs and resolve all routes under one origin."""
        value = value.strip().rstrip("/")
        if not value:
            return ""
        try:
            url = urlsplit(value)
            valid = (
                url.scheme in {"http", "https"}
                and bool(url.hostname)
                and url.username is url.password is None
                and not url.query
                and not url.fragment
            )
            _ = url.port
        except ValueError:
            valid = False
        if not valid:
            raise ValueError(
                "worker_base_url needs an HTTP(S) URL without credentials, query or fragment"
            )
        return value

    @model_validator(mode="after")
    def require_explicit_cleartext_transport(self) -> RenderWorkerConfig:
        """A typo to http:// must not silently send the Immich key in cleartext."""
        url = urlsplit(self.worker_base_url)
        if url.scheme != "http" or self.allow_insecure_http or is_loopback_host(url.hostname or ""):
            return self
        raise ValueError(
            "render.worker_base_url uses cleartext HTTP for a worker that receives the "
            "Immich API key. Use HTTPS, a loopback address, or set "
            "render.allow_insecure_http: true for a network you treat as trusted"
        )


class TitleScreenConfig(BaseModel):
    """Settings for title screens, month dividers, and ending screens."""

    enabled: bool = Field(
        default=True,
        description="Enable title screens, month dividers, and ending screens",
    )

    # Timing
    title_duration: float = Field(
        default=3.5,
        ge=1.0,
        le=10.0,
        description="Duration of opening title screen in seconds",
    )
    month_divider_duration: float = Field(
        default=2.0,
        ge=1.0,
        le=5.0,
        description="Duration of month divider screens in seconds",
    )
    ending_duration: float = Field(
        default=ENDING_SECONDS,
        ge=SHORTEST_ENDING_SECONDS,
        le=15.0,
        description="Duration of ending screen in seconds",
    )
    # A trip's maps (the intro and each location card) fly to the place, then hold
    # still on it for two seconds with its name up; the flight scales with distance.
    map_move_min_seconds: float = Field(
        default=6.0,
        ge=3.0,
        le=15.0,
        description="Seconds a map move to a nearby place lasts, the 2 s still hold included",
    )
    map_move_max_seconds: float = Field(
        default=8.0,
        ge=3.0,
        le=15.0,
        description="Seconds a map move to a far place lasts, the 2 s still hold included",
    )

    # Localization
    locale: Literal[
        "auto",
        "en",
        "fr",
        "nl",
        "de",
        "es",
        "it",
        "pt-BR",
        "pt-PT",
        "pl",
        "cs",
        "sv",
        "ru",
        "ja",
        "zh-Hans",
        "ko",
    ] = Field(
        default="auto",
        description=(
            "Language of the film's text: titles, dates, trip cards (auto follows the host)"
        ),
    )

    # Visual style
    fade_color: FadeColor = Field(
        default="blur",
        description=(
            "How the film goes in and out of its titles and cards: through a blur of its own "
            "pictures, or by a fade to white or black. A film without effects fades to white "
            "where this says blur"
        ),
    )
    style_mode: TitleStyleMode = Field(
        default="auto",
        description="Title style: auto follows mood, random chooses a preset, or select a named preset",
    )
    animated_background: bool = Field(
        default=True,
        description="Enable animated title backgrounds and smooth map flights; false uses "
        "still title backgrounds and three-view map journeys",
    )

    # Month dividers
    show_month_dividers: bool = Field(
        default=True,
        description="Show month divider screens when video spans multiple months",
    )
    month_divider_threshold: int = Field(
        default=2,
        ge=1,
        le=10,
        description="Minimum clips needed in a month to show its divider",
    )

    # Name display
    use_first_name_only: bool = Field(
        default=True,
        description="Use only the first name for titles (e.g., 'John' instead of 'John Smith')",
    )
    # Experimental: small readers wrote titles and summaries that missed too often (#2594).
    llm_titles: bool = Field(
        default=False,
        description=(
            "Experimental: let the configured LLM name special days and write the film's "
            "summary (the second half of its Immich description). Off: the app titles every "
            "film and the description is the title. --llm-title/--no-llm-title decides per run"
        ),
    )

    @model_validator(mode="after")
    def order_map_move_seconds(self) -> TitleScreenConfig:
        """A far flight never runs shorter than a near one."""
        if self.map_move_max_seconds < self.map_move_min_seconds:
            raise ValueError(
                "title_screens.map_move_max_seconds must be at least map_move_min_seconds"
            )
        return self

    @property
    def plain_fade_color(self) -> str:
        """The colour a film without effects fades through: white unless black was asked for."""
        return "black" if self.fade_color == "black" else "white"


class PhotoConfig(BaseModel):
    """Photo-to-video animation settings."""

    enabled: bool = Field(default=True, description="Include photos in memory videos")
    duration: float = Field(
        default=4.0,
        ge=1.0,
        le=10.0,
        description="Duration per single photo clip in seconds",
    )
    burst_window_seconds: float = Field(
        default=300.0,
        ge=0.0,
        le=3600.0,
        description=(
            "Photos this close together and visually near-identical are one burst; "
            "only the best-scored frame is kept (0 disables burst de-duplication)"
        ),
    )
    burst_hash_threshold: int = Field(
        default=8,
        ge=0,
        le=64,
        description="Perceptual-hash bits two photos may differ by and still be one burst",
    )
