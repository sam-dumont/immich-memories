"""Versioned, path-free job contract. The Immich key (the app's own) is an ephemeral input."""

from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    AnyHttpUrl,
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    field_validator,
    model_validator,
)

from immich_memories.api.compatibility import ApiVersionPolicy
from immich_memories.config.models.effects import EffectsConfig
from immich_memories.config.models.network import NetworkConfig
from immich_memories.config.models.render import TitleScreenConfig
from immich_memories.config.models.resources import PRIMARY_ACCOUNT, is_account_name
from immich_memories.processing.encoding_plan import HdrMode


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class AccountAccess(Contract):
    api_key: SecretStr
    api_version: ApiVersionPolicy = ApiVersionPolicy.AUTO

    @field_validator("api_key")
    @classmethod
    def require_key(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().strip():
            raise ValueError("an Immich key is required")
        return value


class ImmichAccess(AccountAccess):
    url: AnyHttpUrl
    accounts: dict[str, AccountAccess] = Field(default_factory=dict, max_length=32)

    @field_validator("accounts")
    @classmethod
    def valid_accounts(cls, accounts):
        if any(not is_account_name(name) for name in accounts):
            raise ValueError("Invalid render account name")
        return accounts


class LiveCertificate(Contract):
    version: Literal["editorial-live-render-v1"]
    material: dict
    selected_interval: tuple[float, float]

    @model_validator(mode="after")
    def valid_material(self):
        from immich_memories.processing.live_material import LiveRenderMaterial

        material = LiveRenderMaterial.from_dict(self.material)
        material.displayed_interval(*self.selected_interval)
        for entry in material.source_entries:
            UUID(entry.still_id)
            UUID(entry.video_id)
        return self


class Clip(Contract):
    asset_id: UUID
    start: float = Field(ge=0)
    end: float = Field(gt=0)
    render_mode: Literal["motion", "still"]
    render_frame_seconds: float | None = Field(default=None, ge=0)
    live: LiveCertificate | None = None
    rotation_override: Literal[0, 90, 180, 270] | None = None
    # The clip's own audio is music or singing (#1951): the mix steps the soundtrack
    # aside over its window.
    has_music: bool = False
    # Music an app put under an edited export: the clip plays without its own sound.
    sound_off: bool = False
    # Speech heard in the source, (start, end) seconds on its own clock: J and L cuts
    # keep every word whole (#2474).
    speech: list[tuple[float, float]] = Field(default_factory=list, max_length=1000)
    llm_emotion: str | None = Field(default=None, max_length=100)

    @model_validator(mode="after")
    def forward_interval(self):
        if self.end <= self.start:
            raise ValueError("clip interval must move forward")
        if self.render_frame_seconds is not None and self.render_mode != "still":
            raise ValueError("a frame timestamp requires still mode")
        return self


class SongCues(Contract):
    bars: list[float] = Field(default_factory=list, max_length=20_000)
    peak: float | None = Field(default=None, ge=0)
    # A clip of the cut, or an effect that has none of them: a map, or a wall of other pictures.
    moment: str | None = Field(default=None, max_length=100)
    chapters: list[tuple[Annotated[str, Field(max_length=100)], float]] = Field(
        default_factory=list, max_length=500
    )
    quiet: list[tuple[float, float]] = Field(default_factory=list, max_length=100)
    chorus: list[tuple[float, float]] = Field(default_factory=list, max_length=100)


class RenderPlan(Contract):
    clips: list[Clip] = Field(min_length=1, max_length=500)
    transition: Literal["cut", "crossfade", "smart", "none"] = "crossfade"
    transition_duration: float = Field(default=0.5, ge=0, le=3)
    # The film's music beats, made before the render, for cuts on the beat (#2473).
    beats: list[float] = Field(default_factory=list, max_length=20_000)
    beat_period: float = Field(default=0.0, ge=0, le=4)
    # The same music's bar lines, which the cuts prefer (#3136).
    song_cues: SongCues = Field(default_factory=SongCues)
    # Neighbouring clips that share one slot of the canvas, as the app decided (#2468).
    shared_slots: list[list[UUID]] = Field(default_factory=list, max_length=250)

    @model_validator(mode="after")
    def bounded_cut(self):
        ids = [clip.asset_id for clip in self.clips]
        if len(set(ids)) != len(ids):
            raise ValueError("a cut cannot repeat an asset")
        if sum(clip.end - clip.start for clip in self.clips) > 3600:
            raise ValueError("a cut cannot exceed one hour of content")
        return self

    @model_validator(mode="after")
    def neighbouring_slots(self):
        ids = [clip.asset_id for clip in self.clips]
        shared = [asset_id for slot in self.shared_slots for asset_id in slot]
        if len(set(shared)) != len(shared):
            raise ValueError("a clip shares at most one slot")
        for slot in self.shared_slots:
            if not 2 <= len(slot) <= 3 or any(asset_id not in ids for asset_id in slot):
                raise ValueError("a shared slot holds two or three clips of the cut")
            start = ids.index(slot[0])
            if ids[start : start + len(slot)] != slot:
                raise ValueError("a shared slot holds neighbouring clips in the cut's order")
        return self


class TitleSettings(TitleScreenConfig, Contract):
    """The title inputs the app resolved, so the worker re-derives none of them."""

    enabled: bool = False
    title: str = Field(default="", max_length=300)
    subtitle: str = Field(default="", max_length=300)


class MemorySettings(Contract):
    """What the film is, which is also half of the timing policy the binding froze."""

    memory_type: str | None = Field(default=None, max_length=64)
    target_duration_seconds: float = Field(gt=0, le=3600)
    # The route maps' own time on top of it.
    map_seconds: float = Field(default=0.0, ge=0, le=3600)
    date_start: date | None = None
    date_end: date | None = None
    person_name: str | None = Field(default=None, max_length=300)
    # Absent from an app that predates it: the film is about `person_name` alone.
    memory_people: tuple[Annotated[str, Field(max_length=300)], ...] = Field(
        default=(), max_length=100
    )
    preset_params: dict = Field(default_factory=dict)

    @field_validator("preset_params", mode="before")
    @classmethod
    def tagged_dates(cls, value: object) -> object:
        """Give back the dates and instants the app tagged, such as a special day's run."""
        from immich_memories.processing.dated_values import decode_dated

        return decode_dated(value) if isinstance(value, dict) else value

    @field_validator("preset_params")
    @classmethod
    def trip_calendar_dates(cls, value: dict) -> dict:
        """Restore trip days for title arithmetic without coercing other preset values."""
        result = value.copy()
        for key in ("trip_start", "trip_end"):
            day = result.get(key)
            if day is None:
                continue
            if isinstance(day, datetime):
                day = day.date()
            elif isinstance(day, str):
                try:
                    day = date.fromisoformat(day)
                except ValueError as exc:
                    raise ValueError(f"{key} must be an ISO calendar date") from exc
            if not isinstance(day, date):
                raise ValueError(f"{key} must be an ISO calendar date")
            result[key] = day
        return result


class TimingBinding(Contract):
    """`bind_editorial_timeline` output, verbatim. Its digest is the job's identity."""

    policy: dict
    timeline: dict
    source_ids: list[str] = Field(min_length=1, max_length=500)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class OutputSettings(Contract):
    codec: Literal["h264", "h265"] = "h264"
    resolution: Literal["720p", "1080p", "4k"] = "1080p"
    orientation: Literal["landscape", "portrait", "square"] = "landscape"
    crf: int = Field(default=23, ge=0, le=51)
    hdr_mode: HdrMode = HdrMode.SDR
    codec_policy: Literal["strict", "prefer_hardware"] = "strict"
    quality: Literal["high", "balanced", "fast"] = "balanced"


class RenderOptions(Contract):
    scale_mode: Literal["fit", "blur", "crop", "auto", "faces"] = "blur"
    add_date_overlay: bool = False
    add_place_overlay: bool = False
    privacy_mode: bool = False
    photo_duration: float = Field(default=4.0, ge=1.0, le=10.0)
    homebase_latitude: float = Field(default=0.0, ge=-90, le=90)
    homebase_longitude: float = Field(default=0.0, ge=-180, le=180)


class NetworkSettings(NetworkConfig, Contract):
    """The caller's permission for map tiles. Geocoding is never done here (#3245)."""


# Private text: kept out of every repr, so no log or traceback says where a film was made.
PlaceText = Annotated[str | None, Field(max_length=300, repr=False)]


class ShotPlaceText(Contract):
    """What the app shows for one shot: on a location card, and as its caption."""

    name: PlaceText
    caption: PlaceText


class TripStopText(Contract):
    """A stop the trip's opening map flies to, under the name the app gave it."""

    lat: float = Field(ge=-90, le=90, repr=False)
    lon: float = Field(ge=-180, le=180, repr=False)
    name: str = Field(max_length=300, repr=False)


class PlaceTexts(Contract):
    """The film's place texts as the app resolved them; the worker names no place itself."""

    shots: dict[UUID, ShotPlaceText]
    trip_stops: list[TripStopText] | None = Field(default=None, max_length=500)


class EffectsSettings(EffectsConfig, Contract):
    """The app's own setting: a saved film leaves out what takes more than the level set since."""


class FilmEffectsPart(Contract):
    """What only the app knows of the film's effects. None of it goes in a repr or a log."""

    settings: EffectsSettings
    # The app's sealed plan (`analysis.dynamic.units.plan_record`); None for a film without one
    # whose photos still fill the screen around their faces.
    plan: dict | None = Field(default=None, repr=False)
    # The playing Live Photos that may stand still in a group.
    standing: list[UUID] = Field(default_factory=list, max_length=500)
    # The extra pictures the app let through. Any other one is not shown.
    pictures: list[UUID] = Field(default_factory=list, max_length=10_000)
    # What the app saw on each photo besides the faces Immich has; None where it couldn't look.
    heads: dict[UUID, dict | None] = Field(default_factory=dict, max_length=500, repr=False)
    captions: dict[str, Annotated[str | None, Field(max_length=300)]] = Field(
        default_factory=dict, max_length=1000, repr=False
    )
    # The ways its maps draw: real positions, of the days shown and no other.
    routes: dict | None = Field(default=None, repr=False)


class RenderRequest(Contract):
    version: Literal[1] = 1
    render_attempt: UUID | None = None
    memory_key: str = Field(min_length=1, max_length=256)
    immich: ImmichAccess
    asset_accounts: dict[UUID, str] = Field(default_factory=dict, max_length=10000)
    plan: RenderPlan
    memory: MemorySettings
    titles: TitleSettings = Field(default_factory=TitleSettings)
    network: NetworkSettings = Field(default_factory=NetworkSettings)
    # No default: without it the worker would have to name the places itself, wrongly (#3245).
    places: PlaceTexts
    timing: TimingBinding
    # No default: an envelope that forgets the audience gate's trims is silently
    # wrong, so its absence has to be a refusal rather than an empty map.
    certified_content_intervals: dict[UUID, tuple[float, float]]
    output: OutputSettings = Field(default_factory=OutputSettings)
    options: RenderOptions = Field(default_factory=RenderOptions)
    # Absent from an app that has none to send, or predates them: a film without effects.
    effects: FilmEffectsPart | None = Field(default=None, repr=False)

    @model_validator(mode="after")
    def known_accounts(self):
        if set(self.asset_accounts.values()) - {PRIMARY_ACCOUNT, *self.immich.accounts}:
            raise ValueError("Asset route names an account missing from the render request")
        return self


class JobStatus(Contract):
    model_config = ConfigDict(extra="forbid", frozen=True)
    job_id: UUID
    memory_key: str
    plan_digest: str
    worker_id: UUID
    submitted_at: datetime
    state: Literal["queued", "running", "ready", "failed", "consumed", "expired"] = "queued"
    phase: str = "queued"
    progress: float = 0
    message: str = ""
    error: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    # How long this job may queue and run; it grows with the film (`render_budget_seconds`).
    deadline_seconds: float | None = None
    # What the app needs to re-run publish_validated_output on the bytes it gets
    # back, and to mix music against the sequence only the assembler ever saw.
    encoder: str | None = None
    encoding_plan: dict | None = None
    probe: dict | None = None
    # Sent as Repr-Digest with the film; with it, the app skips its own decode
    # of bytes the worker already decoded.
    output_sha256: str | None = None
    render_metrics: dict | None = None
    music_mute_windows: list[tuple[float, float]] | None = None
    clips: tuple[dict, ...] = ()
    degradations: tuple[str, ...] = ()
    # Optional, so an app that predates it reads the status unchanged.
    backend: str | None = None
    shot_times: dict[str, tuple[float, float]] | None = None
    film_parts: list[dict] | None = None
    # Shots that play with less than was chosen, because Immich did not come back in time.
    shots_lessened: int = 0
    # What became of the film's effects, for the app to lay the film out again.
    effects: dict | None = None
