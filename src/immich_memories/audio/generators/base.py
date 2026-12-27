"""Abstract base for music generation backends and stem separation.

Defines the interface that all music generation backends must implement,
plus a Protocol for stem separation (Demucs local or MusicGen API).
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from immich_memories.audio.music_generator_models import MusicStems
from immich_memories.audio.style_gate import StyleGate
from immich_memories.security import private_temp_dir

if TYPE_CHECKING:
    from immich_memories.audio.mood_analyzer import VideoMood
    from immich_memories.audio.music_brief import MusicBrief
    from immich_memories.audio.score_shape import FilmShape

logger = logging.getLogger(__name__)


class GenerationFailure(RuntimeError):
    """A backend failed in a way it can describe safely.

    ``reason`` is written by the backend and never holds a URL, key or config value, so the
    music chain may log it; the exception's own text may carry the server's answer and is not.
    """

    def __init__(self, message: str, *, reason: str) -> None:
        super().__init__(message)
        self.reason = reason


class GenerationTimeout(GenerationFailure):
    """A backend ran out of its time. It hangs, so asking it the same way again only adds load."""


@dataclass
class GenerationRequest:
    """Request to generate music.

    This is the backend-agnostic representation of what music to generate.
    Each backend translates this into its own API/library calls.
    """

    # What to generate
    prompt: str = ""
    scenes: list[dict[str, Any]] = field(default_factory=list)
    duration_seconds: int = 60

    # Generation options
    variation_index: int = 0
    crossfade_duration: float = 2.0
    memory_type: str | None = None
    # How often a photo cut lands, so the tempo can be chosen to match it.
    photo_cadence_seconds: float | None = None
    # The reader's full music judgment (energy, tempo, genre yields), when a
    # text mood step ran. Backends that only take a prompt string ignore it.
    mood_detail: VideoMood | None = None
    # What the film earned of the very energetic styles (`style_gate`); the default earns none.
    style_gate: StyleGate = field(default_factory=StyleGate)

    # The film's genre and instruments (`music_brief`). Backends that cannot follow one
    # ignore it and build their request from the fields above.
    brief: MusicBrief | None = None
    # Where the film's biggest moment falls (`film_shape`). Flash shapes its score to it;
    # None, and the other backends, play the song through.
    film_shape: FilmShape | None = None

    # Output
    output_dir: Path = field(default_factory=lambda: private_temp_dir("musicgen"))

    # A bounded take keeps all scene moods, without generating their full combined length.
    # None preserves backends' ordinary multi-scene duration behavior.
    duration_limit_seconds: int | None = None

    # The film's musical identity: the style it draws, and with ``variation_index`` the
    # model's own seed.
    seed: int | None = None

    @property
    def is_multi_scene(self) -> bool:
        """Whether this is a multi-scene soundtrack request."""
        return len(self.scenes) > 1


@dataclass
class GenerationResult:
    """Result from a music generation backend."""

    audio_path: Path
    duration_seconds: float = 0.0
    prompt: str = ""
    backend_name: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)
    cuts_follow: bool = True


class MusicGenerator(ABC):
    """Abstract base class for music generation backends.

    All music generation backends (MusicGen API, ACE-Step lib/API, etc.)
    implement this interface. The application code only interacts with
    this interface, never with backend-specific details.

    Usage:
        async with generator:
            result = await generator.generate(request)
    """

    @property
    @abstractmethod
    def name(self) -> str:
        """Human-readable backend name (e.g., 'MusicGen', 'ACE-Step')."""

    @property
    def max_take_seconds(self) -> int | None:
        """The longest take one request yields, or None when one request covers any film.

        A longer film loops the one song a capped backend makes.
        """
        return None

    @property
    def cuts_follow(self) -> bool:
        """Whether a film's cuts follow the beat of this backend's music."""
        return True

    @abstractmethod
    async def is_available(self) -> bool:
        """Check if this backend is usable (dependencies installed, API reachable, etc.)."""

    @abstractmethod
    async def generate(
        self,
        request: GenerationRequest,
        progress_callback: Any | None = None,
    ) -> GenerationResult:
        """Generate music from a request.

        Args:
            request: What music to generate.
            progress_callback: Optional callback(status, progress, detail).

        Returns:
            GenerationResult with path to generated audio.
        """

    async def health_check(self) -> dict[str, Any]:
        """Detailed health/status info. Override for richer info."""
        available = await self.is_available()
        return {"backend": self.name, "available": available}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):  # noqa: B027
        pass


@runtime_checkable
class StemSeparator(Protocol):
    """Protocol for audio stem separation backends.

    Implemented by DemucsLocalBackend (in-process) and MusicGenBackend (API).
    The pipeline uses this to decouple stem separation from generation.
    """

    @property
    def name(self) -> str: ...

    async def is_available(self) -> bool: ...

    async def separate_stems(
        self,
        audio_path: Path,
        output_dir: Path,
        progress_callback: Any | None = None,
    ) -> MusicStems: ...
