"""Configuration models for the music under a memory.

A local library to pick from, or one of the two generators that write a track
for the video instead.
"""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar, Literal

from pydantic import BaseModel, Field, field_validator

from immich_memories.config.models.resources import http_url_or_blank


class AudioConfig(BaseModel):
    """Soundtrack policy: whether films get music, your own music folder, and how
    auto-generated music is vetted.

    Generation picks its backend from `ace_step.enabled` / `musicgen.enabled`
    and the `--music` / `--no-music` flags; ducking and fades are fixed in the
    mixer.
    """

    no_music: bool = Field(
        default=False,
        description=(
            "Render films without music unless a run asks for it (`--music`, or a "
            "track picked in the web render panel); automation follows it too"
        ),
    )
    soundtrack: Literal["auto", "recordings", "song"] = Field(
        default="auto",
        description=(
            "With `auto`, a film plays its recorded music when a performance fills more than half "
            "the film and there is enough music. Otherwise it gets a song. `recordings` tries the "
            "recordings for every film. `song` always picks a song"
        ),
    )
    local_music_dir: str = Field(
        default="~/Music/Memories",
        description=(
            "Your own music, one subfolder per mood like the bundled tracks. Films pick "
            "from it by mood before the bundled tracks; a mood it lacks plays bundled ones"
        ),
    )
    refused_genres: list[str] = Field(
        default_factory=list,
        description=(
            "Genres your films never play, in your own words: `metal`, `smooth jazz`, `funk`. "
            "A word refuses every genre with it in the name, and a family's name (`hip hop`) the "
            "whole family. Empty refuses nothing. The music you chose yourself still plays"
        ),
    )
    max_regenerations: int = Field(
        default=2,
        ge=0,
        le=3,
        description="Ignored: generated music is one take and is never regenerated",
    )

    @property
    def local_music_path(self) -> Path:
        """Get the expanded local music directory path."""
        return Path(self.local_music_dir).expanduser()


class MusicGenConfig(BaseModel):
    """Settings for AI music generation via MusicGen API."""

    ENV_REFERENCE_FIELDS: ClassVar[frozenset[str]] = frozenset({"api_key", "base_url"})

    enabled: bool = Field(
        default=False,
        description="Enable AI music generation using MusicGen API",
    )
    base_url: str = Field(
        default="http://localhost:8000",
        description="MusicGen API server URL",
    )
    api_key: str = Field(
        default="",
        description="MusicGen API key for authentication",
    )
    timeout_seconds: int = Field(
        default=10800,  # 3 hours
        ge=60,
        le=18000,  # Up to 5 hours max
        description="Maximum time to wait per music generation job (seconds)",
    )
    num_versions: int = Field(
        default=3,
        ge=1,
        le=5,
        description="Number of music versions to generate for selection",
    )
    hemisphere: str = Field(
        default="north",
        description="Hemisphere for seasonal music prompts ('north' or 'south')",
    )

    _http_url = field_validator("base_url")(http_url_or_blank)


class ACEStepConfig(BaseModel):
    """Settings for ACE-Step music generation.

    ACE-Step 1.5 can run locally as a Python library (preferred for desktop)
    or via a remote Gradio API server.
    """

    ENV_REFERENCE_FIELDS: ClassVar[frozenset[str]] = frozenset(
        {"api_url", "api_key", "flash_api_url", "flash_api_key"}
    )

    enabled: bool = Field(
        default=False,
        description="Enable ACE-Step music generation",
    )
    mode: Literal["lib", "api"] = Field(
        default="api",
        description="Generation mode: 'api' for remote REST server (default), 'lib' for local library (requires Python 3.12)",
    )
    api_url: str = Field(
        default="http://localhost:8000",
        description="ACE-Step REST API server URL (only used in API mode)",
    )
    api_key: str = Field(
        default="",
        description="API key for ACE-Step server authentication (optional)",
    )
    flash_api_url: str = Field(
        default="",
        description=(
            "URL of a Flash service (`python -m immich_memories.audio.generators.flash_service`) "
            "that makes ACE Music V1 Flash takes for this host. Used in API mode with "
            "model_variant 'auto' or 'flash'; empty uses the ACE-Step server above. When the "
            "service does not answer, the film plays the bundled library"
        ),
    )
    flash_api_key: str = Field(
        default="",
        description="Bearer token of the Flash service (optional; the service sets its own)",
    )
    model_variant: str = Field(
        default="auto",
        description=(
            "Which model makes the music. 'auto' generates with ACE Music V1 Flash where the "
            "host holds it and it is installed (a Mac with 16 GB or more of unified memory, or "
            "an NVIDIA GPU with 4 GB or more). Without Flash installed it uses the 4B XL turbo "
            "ACE-Step model, deprecated, on a Mac with 64 GB or more or a GPU with 16 GB or more, and plays "
            "the bundled library below that or when the model fails to load (never the 2B "
            "model). 'flash' pins Flash. In API mode with flash_api_url set, Flash is made by that "
            "service; otherwise it generates only when the ACE-Step server reports an XL model. 'xl-turbo' pins ACE-Step XL (in API mode: states that the server runs "
            "XL); 'turbo'/'base' pin the weaker 2B family and log a warning"
        ),
    )
    lm_model_size: str = Field(
        default="1.7B",
        description="Language model size: '0.6B', '1.7B', or '4B'",
    )
    use_lm: bool = Field(
        default=False,
        description=(
            "Use the 5Hz language model's 'thinking mode'. Off by default: it rewrites "
            "the caption and invents its own genre metadata, which drifts instrumental "
            "prompts off-brief, and it dominates generation time (~45s -> ~17s per "
            "60s track when disabled). Enable for prompt-following on complex briefs. In API "
            "mode, off also tells the server to skip its planner and keep the caption."
        ),
    )
    cpu_offload: bool = Field(
        default=True,
        description=(
            "Move local CUDA music models back to CPU between phases to reduce VRAM use. "
            "False keeps them on CUDA for speed when memory permits. Ignored by the "
            "Apple Silicon runtime and API mode; the host memory guard still applies."
        ),
    )
    num_versions: int = Field(
        default=3,
        ge=1,
        le=5,
        description="Number of music versions to generate for selection",
    )
    hemisphere: str = Field(
        default="north",
        description="Hemisphere for seasonal music prompts ('north' or 'south')",
    )
    timeout_seconds: int = Field(
        default=3600,
        ge=60,
        le=18000,
        description=(
            "Maximum time per generation job (seconds); a Flash song gets 30 more for each "
            "second of music asked"
        ),
    )

    _http_url = field_validator("api_url")(http_url_or_blank)
