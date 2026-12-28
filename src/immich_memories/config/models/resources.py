"""Configuration models for the resources a run uses.

The Immich server it reads from, the local cache it writes through, and the
hardware it encodes on. `${VAR}` expansion lives here too: each config model names
the fields that take a reference in `ENV_REFERENCE_FIELDS`, and the loader expands
those in config.yaml only.
"""

from __future__ import annotations

import logging
import os
import re
from pathlib import Path
from typing import Any, ClassVar, Literal, get_args, get_origin
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_serializer, field_validator

from immich_memories.api.compatibility import ApiVersionPolicy

logger = logging.getLogger(__name__)


_ENV_REFERENCE = re.compile(r"\$\{([^}]+)\}")
# Only reported, never expanded. `$USER` is set on every login shell, so a
# password like `S3cret$USER!` used to become `S3cretsam!` -- and the user sees
# "wrong password" with no path to the cause.
_BARE_ENV_REFERENCE = re.compile(r"\$([A-Za-z_][A-Za-z0-9_]*)")


def has_unresolved_env_reference(value: str) -> bool:
    """Whether a `${VAR}` survived expansion, meaning the variable is not set."""
    return _ENV_REFERENCE.search(value) is not None


def expand_env_vars(value: str, *, where: str = "A config value") -> str:
    """Expand `${VAR}` references in a config value.

    Only the delimited form expands. A bare `$NAME` is left exactly as written,
    because these fields hold passwords and API keys, and a `$` in a secret is
    ordinary: silently turning part of a credential into the value of an
    environment variable is worse than not expanding it, since the failure
    surfaces as a rejected login rather than as a config error. `where` names the
    field in the warning a bare reference gets; the value itself is never echoed.
    """

    def replacer(match: re.Match[str]) -> str:
        return os.environ.get(match.group(1), match.group(0))

    expanded = _ENV_REFERENCE.sub(replacer, value)
    _warn_about_bare_references(expanded, where)
    return expanded


def _warn_about_bare_references(value: str, where: str) -> None:
    """Tell anyone relying on the old bare `$NAME` form why it stopped working.

    Dropping a documented form silently would trade one quiet surprise for
    another, so a bare reference that names a variable which actually exists is
    reported. A `$` that matches nothing stays silent -- that is just a password. The
    warning names the field, never the reference: it sits inside what may be a secret.
    """
    if any(match.group(1) in os.environ for match in _BARE_ENV_REFERENCE.finditer(value)):
        logger.warning(
            "%s contains a bare $NAME reference to an environment variable, which is not "
            "expanded; write ${NAME} if you meant the variable.",
            where,
        )


def expand_file_references(model: type[BaseModel], data: dict, prefix: str = "") -> dict:
    """Expand `${VAR}` in a config.yaml mapping, in the fields `model` marks for it.

    Only config.yaml goes through this. A value saved from Settings or set in the
    environment is taken literally: whoever can save a setting must not be able to read
    any environment variable back through it. Each model lists its fields in
    `ENV_REFERENCE_FIELDS`; nested sections and named accounts are walked.
    """
    marked: frozenset[str] = getattr(model, "ENV_REFERENCE_FIELDS", frozenset())
    expanded = data.copy()
    for name, field in model.model_fields.items():
        key = next((k for k in (field.alias, name) if k and k in data), None)
        if key is None:
            continue
        value = data[key]
        if name in marked and isinstance(value, str):
            expanded[key] = expand_env_vars(value, where=f"{prefix}{key}")
        elif isinstance(value, dict):
            expanded[key] = _expand_section(field.annotation, value, f"{prefix}{key}.")
    return expanded


def _expand_section(annotation: Any, value: dict, prefix: str) -> dict:
    for candidate in (annotation, *get_args(annotation)):
        if isinstance(candidate, type) and issubclass(candidate, BaseModel):
            return expand_file_references(candidate, value, prefix)
        if get_origin(candidate) is dict:
            item = get_args(candidate)[1]
            if isinstance(item, type) and issubclass(item, BaseModel):
                return {
                    name: expand_file_references(item, entry, f"{prefix}{name}.")
                    if isinstance(entry, dict)
                    else entry
                    for name, entry in value.items()
                }
    return value


def http_url_or_blank(value: str) -> str:
    """Refuse a server URL that is not http:// or https://; blank means unset.

    Every one of these is called with a credential or shown as a link, so a
    `javascript:` or `file:` value is never one to keep. A `${VAR}` left unexpanded
    passes: its variable is unset, so nothing is called with it, and refusing it here
    would stop the config loading at all (the first-run page included).
    """
    if not value or has_unresolved_env_reference(value):
        return value
    url = urlsplit(value)
    if url.scheme not in {"http", "https"} or not url.hostname:
        raise ValueError("must be an http:// or https:// URL")
    if url.username is not None or url.password is not None:
        # WHY: `netloc` (which carries `user:pass@`) reaches error messages and logs via
        # the transport diagnostics; the api key is the credential this app uses.
        raise ValueError("must not embed a username or password: use immich.api_key")
    return value


PRIMARY_ACCOUNT = "primary"
# Lowercase with single underscores: an env override lowercases the name it reads, and a
# double underscore would split it into two levels (IMMICH_MEMORIES_IMMICH__ACCOUNTS__<NAME>__URL).
_ACCOUNT_NAME = re.compile(r"[a-z0-9]+(?:_[a-z0-9]+)*")
ACCOUNT_NAME_RULE = (
    f"lowercase letters and digits joined by single underscores, and not {PRIMARY_ACCOUNT!r}"
)


def is_account_name(name: str) -> bool:
    """Whether `name` may name an extra Immich account, configured or not yet."""
    return name != PRIMARY_ACCOUNT and _ACCOUNT_NAME.fullmatch(name) is not None


class ImmichConnection(BaseModel):
    """Where one Immich account is and the key that reads it."""

    ENV_REFERENCE_FIELDS: ClassVar[frozenset[str]] = frozenset({"url", "api_key"})

    url: str = Field(default="", description="Immich server URL")
    api_key: str = Field(default="", description="Immich API key")
    api_version: ApiVersionPolicy = ApiVersionPolicy.AUTO

    @field_serializer("api_version")
    def serialize_api_version(self, value: ApiVersionPolicy) -> str:
        """Serialize the policy as a portable YAML/JSON string."""
        return value.value

    _http_url = field_validator("url")(http_url_or_blank)


class ImmichConfig(ImmichConnection):
    """The primary Immich account (read and upload target), plus named extra accounts.

    An extra account is only read by a run that selects it by name; the name is what a
    person alias bound to that account records.
    """

    native_sharing: bool = Field(
        default=False,
        description="Use verified native person identities while retaining selected owner-account reads",
    )

    accounts: dict[str, ImmichConnection] = Field(
        default_factory=dict,
        description="Extra Immich accounts by name, read only when a run selects them",
    )

    public_url: str = Field(
        default="",
        description=(
            "The Immich address a browser can open, for the links shown to a person "
            "(blank: immich.url). Requests still go to immich.url"
        ),
    )

    _http_public_url = field_validator("public_url")(http_url_or_blank)

    @field_validator("accounts")
    @classmethod
    def _account_names(cls, value: dict[str, ImmichConnection]) -> dict[str, ImmichConnection]:
        for name in value:
            if not is_account_name(name):
                raise ValueError(f"account name {name!r} must be {ACCOUNT_NAME_RULE}")
        return value

    @property
    def link_base(self) -> str:
        """The address links shown to a person start from: public_url, else the server's own."""
        return (self.public_url or self.url).rstrip("/")

    def asset_url(self, asset_id: str | None) -> str | None:
        """A link straight to one asset in Immich's web app, or None without an address."""
        if not asset_id or not self.link_base:
            return None
        return f"{self.link_base}/photos/{asset_id}"

    def album_url(self, album_id: str | None) -> str | None:
        """A link straight to one album in Immich's web app, or None without an address."""
        if not album_id or not self.link_base:
            return None
        return f"{self.link_base}/albums/{album_id}"

    def person_url(self, person_id: str) -> str | None:
        """A link straight to one person in Immich's web app, or None without an address."""
        if not person_id or not self.link_base:
            return None
        return f"{self.link_base}/people/{person_id}"


class DatabaseConfig(BaseModel):
    """Where the store lives. Read before the store opens, so never kept in it."""

    # `${VAR}` so a password can stay out of the file.
    ENV_REFERENCE_FIELDS: ClassVar[frozenset[str]] = frozenset({"url"})

    # YAML says `schema`, which BaseModel already owns as a method name.
    model_config = ConfigDict(
        validate_by_name=True, validate_by_alias=True, serialize_by_alias=True
    )

    url: str = Field(
        default="sqlite:///~/.immich-memories/store.db",
        description="SQLAlchemy URL of the store: a local SQLite file or postgresql://",
    )
    schema_name: str = Field(
        default="immich_memories",
        alias="schema",
        min_length=1,
        description="PostgreSQL schema holding every store table; ignored on SQLite",
    )
    import_from: str = Field(
        default="",
        description="Directory the one-time import of pre-store files reads; blank = "
        "~/.immich-memories",
    )


class HardwareAccelConfig(BaseModel):
    """Hardware acceleration settings."""

    # Auto-detect available hardware by default
    enabled: bool = Field(default=True, description="Enable hardware acceleration")

    # `auto` walks NVIDIA, Apple, Rockchip, QSV, VAAPI and takes the first that can encode.
    # Naming one probes that one only while it encodes. One that can't falls back to
    # the first other backend that can (software only when none does), warns once,
    # and the run record names the backend the film used, never the pin.
    backend: Literal["auto", "none", "nvidia", "apple", "vaapi", "qsv", "rkmpp"] = Field(
        default="auto", description="Which encode backend the render probes"
    )

    # Encoding settings
    encoder_preset: Literal["fast", "balanced", "quality"] = Field(
        default="balanced", description="Encoder speed/quality tradeoff"
    )

    # Decode on GPU (can speed up processing significantly)
    gpu_decode: bool = Field(default=True, description="Use hardware video decoding")


class CacheConfig(BaseModel):
    """Cache settings."""

    directory: str = Field(default="~/.immich-memories/cache")
    database: str = Field(default="~/.immich-memories/cache.db")

    # Video file cache settings
    video_cache_enabled: bool = Field(
        default=True, description="Enable local video file caching to avoid re-downloads"
    )
    video_cache_max_size_gb: float = Field(
        default=10.0, ge=1, le=500, description="Maximum video cache size in GB"
    )
    video_cache_max_age_days: int = Field(
        default=7, ge=1, le=365, description="Maximum age of cached video files in days"
    )

    # Derived-media caches. These had no limit at all: on a real library that was
    # 5.2 GB of previews and 3.5 GB of thumbnails, while the cache page reported
    # thumbnails as capped at 500 MB.
    #
    # 500 MB was sized for the per-clip scorer, which only ever fetched the clips
    # it had already selected. The story-first route annotates every candidate in
    # scope instead, so this budget is a function of library size: measured at
    # 315 KB per Immich preview, one memory's 10,793-candidate scope wants 3.4 GB
    # and one real cache held 12,159 previews for 3.92 GB. At 500 MB every run
    # evicted the previous run's previews, and the next overlapping memory
    # re-downloaded them and re-captioned the assets whose banked caption failure
    # no longer validated. A year, a lifetime or a captioning pass reads every
    # picture in scope, so the real budget is the library: one real install held
    # 50,600 previews in 16 GB, another 57,116 in 19 GB, and both had to raise a
    # 10 GB default. 30 GB holds about 90,000 previews. A bigger library gets a
    # warning naming this key.
    #
    # It is the full Immich preview on purpose, not a smaller derived tile, even
    # though nothing consumes 1440 px: the preview bytes ARE the contact-sheet
    # image and their sha256 is that sheet's identity, the DINOv2 transform wants
    # a 256 px short side that a 400 px caption tile does not have on 16:9, and
    # the duplicate-hash bank and banked caption failures are both keyed on them.
    # Shrinking the rendition is a re-grade, not a config change.
    thumbnail_cache_max_size_mb: float = Field(
        default=30_000.0, ge=50, le=100_000, description="Maximum thumbnail cache size in MB"
    )

    # Each cut's attempt folder (plan, frames, records) had no limit: 10 GB on one install.
    # Unread attempts go first, then the oldest a listed run points at; live, newest-per-cut
    # and day-old attempts always stay (`operations/editorial_runs_budget.py`).
    editorial_runs_max_size_gb: float = Field(
        default=5.0,
        ge=0.5,
        le=500,
        description="Maximum disk for past cut attempts in editorial-runs, in GB",
    )

    @property
    def cache_path(self) -> Path:
        """Get the expanded cache directory path."""
        return Path(self.directory).expanduser()

    @property
    def database_path(self) -> Path:
        """Get the expanded database path."""
        return Path(self.database).expanduser()

    @property
    def video_cache_path(self) -> Path:
        """Get the video cache directory path."""
        return self.cache_path / "video-cache"
