"""Worker-owned settings; requests cannot choose local paths or hardware policy."""

import logging
from pathlib import Path
from typing import Literal

from pydantic import AnyHttpUrl, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger(__name__)

# The encoder families a worker can be pinned to; Apple has no Linux worker.
HardwareBackend = Literal["auto", "none", "nvidia", "qsv", "vaapi"]

# The bearer token guards every render and the Immich key that travels with it.
MIN_TOKEN_LENGTH = 32
_WEAK_WORDS = ("change-me", "changeme", "secret", "password", "example")


class WorkerSettings(BaseSettings):
    # WHY: the app's own `render` section produces IMMICH_MEMORIES_RENDER__WORKER_TOKEN.
    # On the shorter prefix the two differ by one underscore and neither errors.
    model_config = SettingsConfigDict(env_prefix="IMMICH_MEMORIES_RENDER_WORKER_", extra="forbid")
    host: str = "127.0.0.1"
    port: int = Field(default=8093, ge=1, le=65535)
    token: SecretStr
    immich_url: AnyHttpUrl
    directory: Path
    max_jobs: int = Field(default=4, ge=1, le=32)
    retention_seconds: int = Field(default=3600, ge=60, le=86400)
    job_timeout_seconds: int = Field(default=3600, ge=30, le=86400)
    # Deprecated since 1.2 and unused: the app sends the names it resolved (#3245). Accepted
    # until 2.0, so a deployment that sets it keeps starting.
    geocoding_url: str | None = None
    # Which encoder family the films use. `auto` probes NVIDIA, then Quick Sync, then VA-API,
    # as the app does. A named one this host can't use falls back the same way, and /health
    # gives the pin in `reason`.
    hardware_backend: HardwareBackend = "auto"

    @field_validator("token")
    @classmethod
    def require_token(cls, value: SecretStr) -> SecretStr:
        token = value.get_secret_value().strip()
        if not token:
            raise ValueError("a worker bearer token is required")
        if len(token) < MIN_TOKEN_LENGTH or any(word in token.lower() for word in _WEAK_WORDS):
            raise ValueError(
                f"the worker bearer token is too weak: it needs {MIN_TOKEN_LENGTH}+ random "
                "characters; generate one with `openssl rand -hex 32`"
            )
        return value

    @field_validator("geocoding_url")
    @classmethod
    def unused_geocoder(cls, value: str | None) -> str | None:
        if value:
            logger.warning(
                "IMMICH_MEMORIES_RENDER_WORKER_GEOCODING_URL is deprecated and does nothing: "
                "the app sends the place names it resolved. Remove it, and set "
                "network.geocoding_url in the app to choose the geocoder"
            )
        return value or None
