"""Factory for creating music generation backends.

Provides a single entry point to create the right backend
based on configuration, with automatic fallback.
"""

from __future__ import annotations

import logging
from typing import Any

from immich_memories.audio.generators.base import MusicGenerator

logger = logging.getLogger(__name__)


def create_generator(
    backend: str = "musicgen",
    config: Any | None = None,
    *,
    plan: Any | None = None,
) -> MusicGenerator:
    """Create a music generation backend.

    Args:
        backend: Backend name - 'musicgen', 'ace_step', 'ace-step' or 'flash'.
        plan: The Flash rung to run (`flash_plan.rungs`); None reads this host's best.
        config: Backend-specific configuration object.
            - For 'musicgen': MusicGenClientConfig or app's MusicGenConfig
            - For 'ace_step': ACEStepConfig

    Returns:
        Configured MusicGenerator instance.

    Raises:
        ValueError: If the backend name is not recognized.
    """
    backend_lower = backend.lower().replace("-", "_")

    if backend_lower == "musicgen":
        from immich_memories.audio.generators.musicgen_backend import MusicGenBackend

        if config is not None and hasattr(config, "base_url"):
            # It's already a MusicGenClientConfig or compatible
            from immich_memories.audio.music_generator_client import MusicGenClientConfig

            if not isinstance(config, MusicGenClientConfig):
                # Convert from app's MusicGenConfig (pydantic) to client config
                config = MusicGenClientConfig.from_app_config(config)

        return MusicGenBackend(config)

    elif backend_lower == "ace_step":
        from immich_memories.audio.generators.ace_step_backend import (
            ACEStepBackend,
            ACEStepConfig,
        )

        if config is None:
            config = ACEStepConfig()
        elif not isinstance(config, ACEStepConfig):
            # Convert from app config (pydantic model) to ACEStepConfig
            config = app_config_to_ace_step(config)

        return ACEStepBackend(config)

    elif backend_lower == "flash":
        from immich_memories.audio.generators.flash_backend import FlashBackend, FlashConfig

        return FlashBackend(
            FlashConfig(timeout_seconds=getattr(config, "timeout_seconds", 3600))
            if config is not None
            else None,
            plan,
        )

    else:
        raise ValueError(
            f"Unknown music generation backend: {backend!r}. "
            f"Supported backends: 'musicgen', 'ace_step', 'flash'"
        )


def app_config_to_ace_step(app_config) -> Any:
    """Convert an app-level ACEStepConfig (pydantic) to the dataclass config."""
    from immich_memories.audio.generators.ace_step_backend import ACEStepConfig

    kwargs = {}
    # Map fields that exist on both
    for field_name in (
        "mode",
        "api_url",
        "model_variant",
        "lm_model_size",
        "use_lm",
        "disable_offload",
        "hemisphere",
        "timeout_seconds",
    ):
        if hasattr(app_config, field_name):
            kwargs[field_name] = getattr(app_config, field_name)

    # CUDA offload is a local runtime option; API requests only consume api_key.
    kwargs["extra_args"] = {"cpu_offload": getattr(app_config, "cpu_offload", True)}
    # Pass API key via extra_args (used for Bearer auth in API mode)
    api_key = getattr(app_config, "api_key", "")
    if api_key:
        kwargs["extra_args"]["api_key"] = api_key

    return ACEStepConfig(**kwargs)
