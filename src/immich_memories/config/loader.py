"""Configuration loader and main Config class for Immich Memories.

Contains the top-level Config settings class plus global config management
functions (get_config, set_config, init_config_dir).
Re-exported from config.py for backwards compatibility.
"""

from __future__ import annotations

import contextlib
import logging
import os
import stat
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml
from pydantic import Field, PrivateAttr, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource, SettingsConfigDict

from immich_memories.config.models.analysis import AnalysisConfig, SpeechConfig
from immich_memories.config.models.auth import AuthConfig
from immich_memories.config.models.automation import (
    AutomationConfig,
    NotificationConfig,
    TripsConfig,
    UploadConfig,
)
from immich_memories.config.models.editorial import EditorialConfig
from immich_memories.config.models.effects import EffectsConfig
from immich_memories.config.models.free_text import FreeTextConfig
from immich_memories.config.models.inference import InferenceConfig
from immich_memories.config.models.llm import LLMConfig  # noqa: F401
from immich_memories.config.models.network import NetworkConfig
from immich_memories.config.models.render import (
    DefaultsConfig,
    OutputConfig,
    PhotoConfig,
    RenderWorkerConfig,
    TitleScreenConfig,
)
from immich_memories.config.models.resources import (
    CacheConfig,
    DatabaseConfig,
    HardwareAccelConfig,
    ImmichConfig,
    expand_file_references,
    has_unresolved_env_reference,
)
from immich_memories.config.models.server import WILDCARD_HOST, ServerConfig
from immich_memories.config.models.soundtrack import ACEStepConfig, AudioConfig, MusicGenConfig
from immich_memories.config.models.tracks import TracksConfig
from immich_memories.config.models.triage import TriageConfig
from immich_memories.config.models.updates import UpdatesConfig
from immich_memories.config.newer import (
    did_you_mean,
    known_sections,
    leaving_out,
    unknown_choices,
    unknown_sections,
    without_left_out,
)
from immich_memories.config.presets import PresetName, apply_preset
from immich_memories.config.tiers import ProductTier, TierSetting, apply_tier
from immich_memories.config.unsupported import say_once
from immich_memories.deployment_config import DEPLOYMENT_TIER, deployment_defaults, deployment_tier
from immich_memories.logging_config import install_secret_redaction
from immich_memories.security import configured_secret_values

# Tier 2 sections — grouped under `advanced:` in YAML, flat on Config at runtime.
TIER2_SECTIONS = frozenset(
    {
        "analysis",
        "speech",
        "hardware",
        "llm",
        "musicgen",
        "ace_step",
        "server",
        "auth",
        "automation",
        "notifications",
        "triage",
        "editorial",
        "inference",
        "free_text",
    }
)


# Top-level sections that no longer exist. Old config files keep loading; the key is
# dropped with a warning instead of tripping the strict top-level model.
_REMOVED_TOP_LEVEL_SECTIONS = {
    "scoring_priority": "removed in 0.41 — it was never read by the scorer",
}

_WENT_WITH_THE_SCORER = "went with the legacy clip scorer; story-first selection never read it"
_REMOVED_IN_325 = "nothing read it; remove it from your config"

# Keys that went with the legacy clip scorer. Unlike the sections above these are
# warned about and dropped: section models ignore unknown keys, so without the
# warning an old setting would silently do nothing after an upgrade.
_ONE_SONG = "a film gets one song, which loops when the film outlasts it"
_REMOVED_CONFIG_KEYS: dict[str, str] = {
    "scheduler": "the scheduler command is gone; use `auto`, or a cron job or Kubernetes "
    "CronJob that runs `generate`",
    "cache.max_age_days": "nothing expired the cache by age",
    "title_screens.show_decorative_lines": "no shipped title style draws line accents",
    "triage.enabled": "the tier decides when the heads run",
    "triage.bundle": "the head weights are editorial.preparation.head_bundle",
    "content_analysis": _WENT_WITH_THE_SCORER,
    "audio_content": _WENT_WITH_THE_SCORER,
    "transcription": "transcription " + _WENT_WITH_THE_SCORER + " (the transcribe extra is gone)",
    "description_llm": "nothing read it; the editor's descriptions come from editorial.description_model",
    "hardware.gpu_analysis": _WENT_WITH_THE_SCORER,
    "editorial.thin_batched_audience": "the sharing question never goes to an LLM, so there "
    "is no LLM request to batch",
    "photos.max_ratio": _WENT_WITH_THE_SCORER,
    "photos.read_moments": _WENT_WITH_THE_SCORER,
    "photos.moment_gap_seconds": _WENT_WITH_THE_SCORER,
    "photos.moment_hash_threshold": _WENT_WITH_THE_SCORER,
    "cache.preview_cache_max_size_mb": "the web client streams Immich's own previews; "
    "remove it from your config",
    "defaults.output_orientation": "the CLI picks the orientation; remove it from your config",
    "audio.pixabay_api_key": "there is no Pixabay music source; remove it from your config",
    "audio.music_block_seconds": _ONE_SONG,
    "audio.max_music_blocks": _ONE_SONG,
    "defaults.target_duration_minutes": "replaced by per-memory-type defaults and `--duration`",
    "defaults.target_duration_seconds": "replaced by per-memory-type defaults and `--duration`",
    "server.allow_unauthenticated_lan": "without sign-in the UI answers on localhost only; for "
    "LAN access without a login of its own, put it behind your proxy with header sign-in",
    **{
        f"audio.{field}": _REMOVED_IN_325
        for field in (
            "auto_music",
            "music_source",
            "ducking_threshold",
            "ducking_ratio",
            "music_volume_db",
            "fade_in_seconds",
            "fade_out_seconds",
        )
    },
    "analysis.keyframe_interval": _REMOVED_IN_325,
    "hardware.device_index": _REMOVED_IN_325,
    "hardware.gpu_memory_limit": _REMOVED_IN_325,
    "defaults.transition_buffer": _REMOVED_IN_325,
    "ace_step.bf16": _REMOVED_IN_325,
    **{
        f"analysis.{field}": _WENT_WITH_THE_SCORER
        for field in (
            "max_refinement_passes",
            "include_off_timeline_assets",
            "scene_threshold",
            "min_scene_duration",
            "duplicate_hash_threshold",
            "clip_style",
            "use_scene_detection",
            "max_segment_duration",
            "min_segment_duration",
            "max_optimal_duration",
            "target_extraction_ratio",
            "enable_downscaling",
            "analysis_resolution",
            "use_unified_analysis",
            "cut_point_merge_tolerance",
            "silence_threshold_db",
            "min_silence_duration",
            "subject_policy_enabled",
            "max_animal_ratio",
            "max_object_ratio",
        )
    },
}


def _names_removed_key(data: dict, key: str) -> bool:
    section, _, field = key.partition(".")
    if not field:
        return section in data
    block = data.get(section)
    return isinstance(block, dict) and field in block


def _drop_removed_keys(data: dict, path: Path) -> None:
    """Ignore keys whose feature is gone, and name every one of them once.

    The value is dead either way. Refusing to start locked an upgrade out of
    its own app over a line that no longer means anything, and the operator
    still had to edit the file to learn that. Warning says the same thing and
    lets the run continue; retired sections have always been handled this way.
    """
    named = []
    for key, reason in _REMOVED_CONFIG_KEYS.items():
        if not _names_removed_key(data, key):
            continue
        section, _, field = key.partition(".")
        if field:
            data[section].pop(field)
        else:
            data.pop(section)
        named.append(f"  {key}: {reason}")
    if named:
        say_once(
            "Ignoring config keys that no longer exist in %s; delete them to silence this:\n%s",
            path,
            "\n".join(named),
        )


def _drop_app_written_wildcard_host(data: dict, path: Path) -> None:
    """Ignore a `server.host: 0.0.0.0` that the app itself wrote (#507).

    Versions before this one dumped the wildcard default into every saved config, so
    a file carrying that exact value says nothing about what the operator wanted --
    and reading it as a decision is what disabled the localhost default. A --host
    flag, an env var, and any other address in the file are untouched; the file
    heals itself the next time it is saved.
    """
    server = data.get("server")
    if not isinstance(server, dict) or server.get("host") != WILDCARD_HOST:
        return
    del server["host"]
    say_once(
        "Ignoring 'server.host: %s' in %s — older versions wrote that line "
        "automatically, so it does not count as a choice. With authentication "
        "disabled the UI binds 127.0.0.1 unless you pass --host.",
        WILDCARD_HOST,
        path,
    )


def _deep_merge(base: dict, override: dict) -> dict:
    """`override` wins key by key, at every depth.

    A hand-edited `editorial: {preparation: {tier: ...}}` used to replace the whole
    app-written `advanced.editorial.preparation` block and take `detector_python` with
    it, so the next run died in the detector interpreter (#765).
    """
    merged = base.copy()
    for key, value in override.items():
        current = merged.get(key)
        merged[key] = (
            _deep_merge(current, value)
            if isinstance(current, dict) and isinstance(value, dict)
            else value
        )
    return merged


class ConfigShapeError(yaml.YAMLError):
    """The file parsed as YAML but holds a list or a single value, not a mapping of settings."""


def load_yaml_data(path: Path) -> dict:
    """Load and flatten YAML config data (advanced: → top-level)."""
    if not path.exists():
        return {}
    # The path is the operator's own (--config, the config-path environment variable or the
    # default under the home folder); no request ever supplies it. Code scanning flags this as
    # path injection because those inputs are user-controlled in the scanner's model.
    with path.open() as f:
        data = yaml.safe_load(f)
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ConfigShapeError("Configuration must be a mapping of setting names to values")
    if "advanced" in data and isinstance(data["advanced"], dict):
        advanced = data.pop("advanced")
        for section, nested in advanced.items():
            flat = data.get(section)
            if isinstance(flat, dict) and isinstance(nested, dict):
                # Merge setting by setting, at every depth: one hand-edited flat key
                # must not silently discard the rest of the app-written block (#765).
                data[section] = _deep_merge(nested, flat)
            elif section not in data:
                data[section] = nested
    _drop_app_written_wildcard_host(data, path)
    for key, reason in _REMOVED_TOP_LEVEL_SECTIONS.items():
        if key in data:
            data.pop(key)
            logging.getLogger(__name__).warning(
                "Ignoring config section '%s' (%s); delete it from %s", key, reason, path
            )
    _drop_removed_keys(data, path)
    return data


_yaml_source_data: dict = {}
_LOADING = threading.RLock()
_database_source_data: dict = {}


class _MappingSettingsSource(PydanticBaseSettingsSource):
    """A pydantic-settings source over an already-loaded nested dict (YAML, database or deployment defaults)."""

    def __init__(self, settings_cls: type[BaseSettings], data: dict) -> None:
        super().__init__(settings_cls)
        self._data = data

    def get_field_value(self, field, field_name):  # noqa: ANN001
        val = self._data.get(field_name)
        return val, field_name, val is not None

    def __call__(self) -> dict:
        return self._data.copy()


def _stored_settings(yaml_data: dict) -> dict:
    """The database source, opened with nothing but env and the file's `database:` block.

    Never through `get_config()`: the store's location is a bootstrap key, so reading the
    database while the config is still being built must not ask the config where it is.
    """
    from immich_memories.settings_store import load_stored_settings, nest_dotted

    database = dict(yaml_data.get("database") or {})
    for field in ("url", "schema"):
        if value := _env_value(f"IMMICH_MEMORIES_DATABASE__{field.upper()}"):
            database[field] = value
    bootstrap = Config.model_construct(database=DatabaseConfig.model_validate(database))
    return nest_dotted(load_stored_settings(bootstrap))


def _ignored_keys(model: type[BaseSettings], where: str, data: dict) -> tuple[str, ...]:
    """The keys of one layer this version doesn't know, each with the layer it is in."""
    from immich_memories.config.unknown import unknown_paths

    return tuple(
        f"{where}: {key}" for key in (*unknown_sections(model, data), *unknown_paths(model, data))
    )


def _warn_overridden_tier() -> None:
    """Name a file or saved `tier` that the deployment's TIER replaces."""
    if not deployment_tier(os.environ) or _env_value("IMMICH_MEMORIES_TIER"):
        return
    for where, data in (("config.yaml", _yaml_source_data), ("Settings", _database_source_data)):
        if "tier" in data:
            logging.getLogger(__name__).warning(
                "Ignoring tier in %s: this deployment sets it with %s (TIER in the Compose "
                ".env); change it there",
                where,
                DEPLOYMENT_TIER,
            )


def _env_value(name: str) -> str | None:
    """An environment variable read the way pydantic-settings does: case-insensitively."""
    wanted = name.upper()
    return next((v for k, v in os.environ.items() if k.upper() == wanted and v), None)


def _truthy(raw: str) -> bool:
    return raw.lower() in ("true", "1", "yes")


# Shortcut variables beyond IMMICH_MEMORIES_<SECTION>__<FIELD>, applied after load by
# `_apply_env_overrides`: runtime key path -> (variable, parser; None ignores the value).
_ENV_ALIASES: dict[str, tuple[str, Callable[[str], Any]]] = {
    "immich.url": ("IMMICH_URL", str),
    "immich.api_key": ("IMMICH_API_KEY", str),
    "musicgen.enabled": ("MUSICGEN_ENABLED", _truthy),
    "musicgen.base_url": ("MUSICGEN_BASE_URL", str),
    "musicgen.api_key": ("MUSICGEN_API_KEY", str),
    "ace_step.enabled": ("ACE_STEP_ENABLED", _truthy),
    "ace_step.mode": ("ACE_STEP_MODE", lambda raw: raw if raw in ("lib", "api") else None),
    "ace_step.api_url": ("ACE_STEP_API_URL", str),
    "ace_step.api_key": ("ACE_STEP_API_KEY", str),
    "ace_step.flash_api_url": ("ACE_STEP_FLASH_API_URL", str),
    "ace_step.flash_api_key": ("ACE_STEP_FLASH_API_KEY", str),
}
_AUTH_SHORTCUT = ("IMMICH_MEMORIES_AUTH_USERNAME", "IMMICH_MEMORIES_AUTH_PASSWORD")


class Config(BaseSettings):
    """Main configuration for Immich Memories.

    Config tiers (YAML layout; not the product `tier`, which picks basic, gpu or full):
      Tier 1 (top level): tier, immich, defaults, output, audio, title_screens,
                           cache, database, upload, trips, photos, effects
      Tier 2 (advanced:):  analysis, hardware, llm, musicgen, ace_step, server, auth,
                           automation, notifications, triage, editorial, inference, free_text

    At runtime, ALL sections are flat fields on Config (config.analysis, etc.).
    The tier grouping only affects YAML serialization.
    """

    model_config = SettingsConfigDict(
        env_prefix="IMMICH_MEMORIES_",
        env_nested_delimiter="__",
        case_sensitive=False,
        # A validation error's text otherwise carries its input: for a whole-config check
        # that is every key and password in the file, printed by any traceback (#2129).
        hide_input_in_errors=True,
    )

    _unknown_keys: tuple[str, ...] = PrivateAttr(default=())

    @property
    def unknown_keys(self) -> tuple[str, ...]:
        """Ignored key names, without any configuration values."""
        return self._unknown_keys

    _chosen_tier: ProductTier | None = PrivateAttr(default=None)

    @property
    def chosen_tier(self) -> ProductTier | None:
        """The tier the settings name; None for auto, whose answer `tier` holds by now."""
        return self._chosen_tier

    @model_validator(mode="after")
    def _warn_unknown_environment(self) -> Config:
        from immich_memories.config.unknown import unknown_environment

        self._unknown_keys = tuple(
            dict.fromkeys(f"env: {name}" for name in unknown_environment(type(self)))
        )
        for key in self._unknown_keys:
            logging.getLogger(__name__).warning("Ignoring unknown config key %s", key)
        return self

    preset: PresetName | None = Field(
        default=None,
        description="Named profile that fills several knobs at once (fast = CPU-only/NAS); "
        "explicit values win",
    )

    tier: TierSetting = Field(
        default="auto",
        json_schema_extra={"enum": ["auto", "basic", "gpu", "full"]},
        description="auto resolves Basic, GPU or Full from inference capability and the configured LLM; "
        "preparation follows the same tier. Explicit tiers pin comparisons. "
        "Configured titles and music mood work on every tier",
    )

    server: ServerConfig = Field(default_factory=ServerConfig)
    immich: ImmichConfig = Field(default_factory=ImmichConfig)
    defaults: DefaultsConfig = Field(default_factory=DefaultsConfig)
    analysis: AnalysisConfig = Field(default_factory=AnalysisConfig)
    speech: SpeechConfig = Field(default_factory=SpeechConfig)
    output: OutputConfig = Field(default_factory=OutputConfig)
    render: RenderWorkerConfig = Field(default_factory=RenderWorkerConfig)
    cache: CacheConfig = Field(default_factory=CacheConfig)
    database: DatabaseConfig = Field(default_factory=DatabaseConfig)
    hardware: HardwareAccelConfig = Field(default_factory=HardwareAccelConfig)
    llm: LLMConfig = Field(default_factory=LLMConfig)
    audio: AudioConfig = Field(default_factory=AudioConfig)
    musicgen: MusicGenConfig = Field(default_factory=MusicGenConfig)
    ace_step: ACEStepConfig = Field(default_factory=ACEStepConfig)
    title_screens: TitleScreenConfig = Field(default_factory=TitleScreenConfig)
    upload: UploadConfig = Field(default_factory=UploadConfig)
    photos: PhotoConfig = Field(default_factory=PhotoConfig)
    trips: TripsConfig = Field(default_factory=TripsConfig)
    effects: EffectsConfig = Field(default_factory=EffectsConfig)
    network: NetworkConfig = Field(default_factory=NetworkConfig)
    tracks: TracksConfig = Field(default_factory=TracksConfig)
    updates: UpdatesConfig = Field(default_factory=UpdatesConfig)
    auth: AuthConfig = Field(default_factory=AuthConfig)
    automation: AutomationConfig = Field(default_factory=AutomationConfig)
    notifications: NotificationConfig = Field(default_factory=NotificationConfig)
    triage: TriageConfig = Field(default_factory=TriageConfig)
    editorial: EditorialConfig = Field(default_factory=EditorialConfig)
    inference: InferenceConfig = Field(default_factory=InferenceConfig)
    free_text: FreeTextConfig = Field(default_factory=FreeTextConfig)

    @field_validator("tier", mode="before")
    @classmethod
    def reject_renamed_nas_tier(cls, value: Any) -> Any:
        """Refuse the retired `nas` tier name instead of silently mapping it.

        Catches the value from every source (YAML, env vars, saved Settings, the
        deployment preset) because they all populate this one field.
        """
        if value == "nas":
            raise ValueError("tier 'nas' is now called 'basic': set tier: basic")
        return value

    @model_validator(mode="before")
    @classmethod
    def _leave_out_unknown_choices(cls, data: Any) -> Any:
        return without_left_out(data)

    @model_validator(mode="before")
    @classmethod
    def reject_separate_title_reader(cls, data: Any) -> Any:
        """Reject retired title settings without choosing which reader wins."""
        if isinstance(data, dict) and "title_llm" in data:
            raise ValueError(
                "title_llm is removed; configure all model calls in advanced.llm. "
                "Remove the title_llm block from config.yaml and any saved title_llm settings; "
                "see the reader upgrade instructions in run/config-file."
            )
        return data

    @model_validator(mode="after")
    def _check_service_endpoints(self) -> Config:
        from immich_memories.config.endpoint_policy import validate_service_endpoints

        validate_service_endpoints(self)
        return self

    @model_validator(mode="after")
    def _warn_unsupported_keys(self) -> Config:
        # Before the preset and the tier: both assign fields, and those count as set.
        from immich_memories.config.unsupported import apply_moved_keys, warn_unsupported_keys

        warn_unsupported_keys(self)
        apply_moved_keys(self)
        return self

    @model_validator(mode="after")
    def _apply_preset(self) -> Config:
        apply_preset(self)
        return self

    @model_validator(mode="after")
    def _apply_tier(self) -> Config:
        self._chosen_tier = None if self.tier == "auto" else self.tier
        apply_tier(self)
        return self

    @model_validator(mode="after")
    def _warn_reader_configured_but_disabled(self) -> Config:
        """Say loudly that a named reader is off (#1833 defaulted `llm.enabled` to false).

        A 0.103.0 config set `base_url`/`model` with no `enabled` field and got a working
        reader; the same file upgrades straight into model titles, music mood and model
        selection all going dark, with only an INFO tier line and an opt-in preflight check
        to notice. This fires on every load instead, naming the fields set (never their
        values, so a secret `api_key` is named but not printed).
        """
        if not self.llm.enabled and self.llm.configured_fields:
            logging.getLogger(__name__).warning(
                "Reader settings found (%s) but advanced.llm.enabled is false: model "
                "titles, music mood and model selection are off. Add `enabled: true` "
                "under llm to turn them on.",
                ", ".join(self.llm.configured_fields),
            )
        return self

    @classmethod
    def from_yaml(cls, path: Path, *, stored: dict[str, Any] | None = None) -> Config:
        """Load configuration from a YAML file and the settings saved in the database.

        Priority order (highest wins): env vars > YAML file > database > deployment > defaults.
        This ensures IMMICH_MEMORIES_AUTH__ENABLED=false always overrides
        auth.enabled: true in config.yaml, and a line in config.yaml always beats
        what the UI saved.

        Args:
            path: The config file; a missing file reads as empty.
            stored: Saved settings as runtime key paths, used instead of reading the
                database (to check a save before it is written).
        """
        # The layers below are module state the settings sources read, so one load at a time:
        # the web server loads on several request threads, and a load that read another's
        # half-restored layers built a config with no file at all. Reentrant, because a load
        # can open a store whose first-open import loads another config.yaml.
        with _LOADING:
            return cls._from_yaml_layers(path, stored)

    @classmethod
    def _from_yaml_layers(cls, path: Path, stored: dict[str, Any] | None) -> Config:
        global _yaml_source_data, _database_source_data
        # Restored, not cleared, on the way out: reading the stored settings can open a store
        # whose first-open import loads another config.yaml, and clearing here would leave this
        # load building from no file at all (#1484).
        outer = _yaml_source_data, _database_source_data
        # `${VAR}` expands here, in the file layer only: the stored layer and the
        # environment are always taken as written.
        written = load_yaml_data(path)
        _yaml_source_data = expand_file_references(cls, known_sections(cls, written))
        try:
            if stored is None:
                saved = _stored_settings(_yaml_source_data)
            else:
                from immich_memories.settings_store import nest_dotted

                saved = nest_dotted(stored)
            _database_source_data = known_sections(cls, saved)
            config = cls._built()
            ignored = (*_ignored_keys(cls, "file", written), *_ignored_keys(cls, "Settings", saved))
            config._unknown_keys = tuple(dict.fromkeys((*ignored, *config.unknown_keys)))
            for key in ignored:
                logging.getLogger(__name__).warning(
                    "Ignoring unknown config key %s%s", key, did_you_mean(cls, key.split(": ")[1])
                )
            _warn_overridden_tier()
            _arm_log_redaction(config)
            return config
        finally:
            _yaml_source_data, _database_source_data = outer

    @classmethod
    def _built(cls) -> Config:
        """The config of the layers, a choice this version doesn't know left at its default."""
        left_out: tuple[tuple[str, ...], ...] = ()
        while True:
            try:
                with leaving_out(left_out):
                    config = cls()
            except ValidationError as error:
                found = unknown_choices(cls, error)
                if not set(found) - set(left_out):
                    raise
                left_out += found
                continue
            for key in left_out:
                logging.getLogger(__name__).warning(
                    "Ignoring the value of %s: this version doesn't know it, so the default is used",
                    ".".join(key),
                )
            return config

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        yaml_source = _MappingSettingsSource(settings_cls, _yaml_source_data)
        database_source = _MappingSettingsSource(settings_cls, _database_source_data)
        # dotenv_settings intentionally excluded — YAML source replaces it
        return (
            init_settings,
            env_settings,
            # The deployment's TIER ranks with the environment, above the file and Settings.
            _MappingSettingsSource(settings_cls, deployment_tier(os.environ)),
            yaml_source,
            database_source,
            dotenv_settings,
            file_secret_settings,
            _MappingSettingsSource(settings_cls, deployment_defaults(os.environ)),
        )

    @classmethod
    def get_default_path(cls) -> Path:
        """Get the default configuration file path."""
        return Path.home() / ".immich-memories" / "config.yaml"


# Global configuration instance, and the file it was loaded from. The path is
# what makes one process have one configuration source: `--config PATH ui` and
# the settings pages must all read, reload and save that same file, never
# silently falling back to the default path.
_config: Config | None = None
_config_path: Path | None = None


def _arm_log_redaction(config: Config | None) -> None:
    """Teach the log filter this config's secrets so they never reach a log line.

    Called from every path that produces a live Config, because config load is
    the first moment the values exist. Lines logged before it -- startup, a
    config file that fails to parse -- cannot be redacted by construction.
    A None reset installs no values; previously armed redactions stay armed.
    """
    if config is None:
        install_secret_redaction(())
        return
    install_secret_redaction(configured_secret_values(config))


def _llm_key_from_env(llm: LLMConfig) -> str | None:
    """The alias a key may come from, when the config file names none itself.

    Two rules, each learned from a 401. Read the configured provider's own
    alias and never the other family's, because falling back put an unrelated
    credential in the request headers of whichever endpoint was selected. And
    yield to a key the file states: `OPENAI_API_KEY` is the name every
    OpenAI-SDK client reads, a local mlx or vLLM server included, so it does
    not say which endpoint its key belongs to and cannot outrank a file that
    names the host. A `${VAR}` nobody set is not a key, so it does not count
    as one the file stated.
    """
    if llm.api_key and not has_unresolved_env_reference(llm.api_key):
        return None
    return os.environ.get(_llm_key_variable(llm)) or None


def _llm_key_variable(llm: LLMConfig) -> str:
    return "ANTHROPIC_API_KEY" if llm.provider in ("anthropic", "zai") else "OPENAI_API_KEY"


def _apply_env_overrides(config: Config) -> None:
    """Apply the shortcut environment variables (`_ENV_ALIASES`, LLM key, auth pair)."""
    for path, (name, parse) in _ENV_ALIASES.items():
        if (raw := os.environ.get(name)) and (value := parse(raw)) is not None:
            section, field = path.split(".")
            setattr(getattr(config, section), field, value)
    if llm_key := _llm_key_from_env(config.llm):
        config.llm.api_key = llm_key

    # Auth shortcut: set both USERNAME + PASSWORD to auto-enable basic auth
    auth_user, auth_pass = (os.environ.get(name) for name in _AUTH_SHORTCUT)
    if auth_user and auth_pass:
        config.auth.enabled = True
        config.auth.provider = "basic"
        config.auth.username = auth_user
        config.auth.password = auth_pass


def env_alias_overrides(config: Config) -> dict[str, str]:
    """Runtime key paths a shortcut environment variable set, and the variable's name.

    The mechanical `IMMICH_MEMORIES_<SECTION>__<FIELD>` names are not listed here; these
    are the shorter names `_apply_env_overrides` reads after the config is built.
    """
    applied = {
        path: name
        for path, (name, parse) in _ENV_ALIASES.items()
        if (raw := os.environ.get(name)) and parse(raw) is not None
    }
    if deployment_tier(os.environ) and not _env_value("IMMICH_MEMORIES_TIER"):
        applied["tier"] = DEPLOYMENT_TIER
    name = _llm_key_variable(config.llm)
    if os.environ.get(name) and os.environ[name] == config.llm.api_key:
        applied["llm.api_key"] = name
    user_var, password_var = _AUTH_SHORTCUT
    if os.environ.get(user_var) and os.environ.get(password_var):
        applied |= {
            "auth.enabled": user_var,
            "auth.provider": user_var,
            "auth.username": user_var,
            "auth.password": password_var,
        }
    return applied


def get_config(reload: bool = False) -> Config:
    """Get the global configuration instance.

    Args:
        reload: If True, reload from disk even if already loaded.

    Returns:
        The global Config instance.
    """
    global _config

    if _config is None or reload:
        _config = Config.from_yaml(get_config_path())
        _apply_env_overrides(_config)
        # Env vars can introduce credentials the YAML never held.
        _arm_log_redaction(_config)

    return _config


def get_config_path() -> Path:
    """The file the process's configuration was loaded from.

    A `--config PATH` run records PATH here; without one this is the default
    path. Reloads and the settings pages' reads and saves follow it, so a
    reload can never silently switch the process to the default config.
    """
    return _config_path or Config.get_default_path()


def loaded_config_file() -> Path | None:
    """The file this process loaded its config from, when there is one, for a child to load.

    A server started with `--config` builds its automation runners itself; without this the
    `generate` child they start would read the default config, maybe another Immich and store.
    """
    path = get_config_path()
    return path if path.is_file() else None


def config_state_dir(config_path: Path | None = None) -> Path:
    """Where a config's run history and scheduler logs default to: its own folder.

    A `--config PATH` run keeps its store and logs beside PATH instead of under the real
    `$HOME`, so a second setup run under launchd or systemd (which always sees the real
    `$HOME`) can never mix its run history into the main install's store (#2076). The
    default config path already sits in `~/.immich-memories`, so a run with no `--config`
    still lands exactly where it always has. `config_path` lets a caller that is generating
    scheduler files for a config other than the one it has loaded (`auto install --config`)
    name it directly, instead of this process's own loaded path.
    """
    return (config_path or get_config_path()).parent


def load_config(path: Path) -> Config:
    """Load a config file as this process's single configuration source.

    Applies environment overrides and arms log redaction, exactly as
    `get_config()` does for the default path, and records `path` as the source
    a reload returns to.

    Args:
        path: The config file to load.

    Returns:
        The loaded Config, also installed as the global instance.
    """
    global _config, _config_path
    _config_path = path
    _config = Config.from_yaml(path)
    _apply_env_overrides(_config)
    _arm_log_redaction(_config)
    return _config


def set_config(config: Config | None, path: Path | None = None) -> None:
    """Set the global configuration instance.

    Args:
        config: The Config to install, or None to reset the global.
        path: The file the config was loaded from, when it is not the default.
              Resetting the global to None also clears the recorded source.
    """
    global _config, _config_path
    _config = config
    if config is None:
        _config_path = None
    elif path is not None:
        _config_path = path
    _arm_log_redaction(config)


def init_config_dir() -> Path:
    """Initialize the configuration directory structure.

    Returns:
        Path to the configuration directory.
    """
    logger = logging.getLogger(__name__)
    config_dir = Path.home() / ".immich-memories"
    config_dir.mkdir(parents=True, exist_ok=True)

    cache_dir = config_dir / "cache"
    cache_dir.mkdir(parents=True, exist_ok=True)

    projects_dir = config_dir / "projects"
    projects_dir.mkdir(parents=True, exist_ok=True)

    # Enforce restrictive permissions on config directory (owner-only access)
    # This protects API keys and cached data on multi-user systems.
    with contextlib.suppress(OSError):
        for d in (config_dir, cache_dir, projects_dir):
            d.chmod(0o700)

        # Warn if config file has overly permissive permissions
        config_file = config_dir / "config.yaml"
        if config_file.exists():
            mode = config_file.stat().st_mode
            if mode & (stat.S_IRGRP | stat.S_IROTH):
                logger.warning(
                    "Config file %s is readable by other users. Run: chmod 600 %s",
                    config_file,
                    config_file,
                )

    return config_dir
