"""Whether the music this install is set to generate on this machine can run here.

Generated music in `lib` mode runs from a sibling environment that a make target creates next to
each checkout: `.venv-flash` (`make install-flash`) for ACE Music V1 Flash, `.venv-acestep`
(`make install-acestep`) for ACE-Step. A new clone or worktree starts without them, and a render
then falls back to a bundled track with one warning in its log. `doctor` says so before a render
does.
"""

from __future__ import annotations

from immich_memories.audio.generators import flash_environment
from immich_memories.audio.generators.ace_step_backend import ACE_STEP_DEPRECATED
from immich_memories.audio.generators.ace_step_isolated import install_hint, isolated_python
from immich_memories.audio.generators.ace_step_music_path import (
    FLASH_API_ENGINE,
    ladder_text,
    music_path_for,
)
from immich_memories.audio.generators.ace_step_runtime import is_ace_step_importable
from immich_memories.config.loader import Config
from immich_memories.operational_warnings import render_warning
from immich_memories.preflight import CheckResult, CheckStatus


def check_music(config: Config) -> CheckResult:
    """Report whether ACE-Step is installed for this checkout and which source a film uses."""
    ace_step = config.ace_step
    if not ace_step.enabled:
        return CheckResult(
            "Music (ACE-Step)", CheckStatus.SKIPPED, "Not set to run on this machine"
        )
    if ace_step.mode == "lib" and (flash := _flash_row(config)):
        return flash
    installed = isolated_python() is not None or is_ace_step_importable()
    if ace_step.mode == "lib" and not installed:
        return CheckResult(
            "Music (ACE-Step)",
            CheckStatus.WARNING,
            "Set to run here (mode lib), but not installed",
            f"{flash_environment.install_hint()} (or {install_hint()} for ACE-Step), or "
            f"point advanced.ace_step at a server. Until then a render tries {ace_step.api_url} "
            "and then uses a bundled track.",
        )
    path = music_path_for(ace_step)
    if not path.generate:
        return CheckResult(
            "Music (ACE-Step)",
            CheckStatus.WARNING,
            "Films play a bundled track, not generated music",
            render_warning(path.reason),
        )
    if path.engine == FLASH_API_ENGINE:
        return CheckResult(
            "Music (ACE Music V1 Flash)",
            CheckStatus.OK,
            "A Flash server makes the music; films play the bundled library if it does not answer",
            f"Film music: {flash_environment.ATTRIBUTION_TEXT}",
        )
    if ace_step.mode != "lib":
        return CheckResult(
            "Music (ACE-Step)",
            CheckStatus.WARNING,
            "The server runs XL; films generate their music, but ACE-Step is deprecated",
            ACE_STEP_DEPRECATED,
        )
    python = isolated_python()
    # A host that holds Flash would have taken it above; this one runs ACE-Step XL.
    return CheckResult(
        "Music (ACE-Step)",
        CheckStatus.WARNING,
        f"Installed {'for this checkout' if python else 'in this environment'}, but deprecated",
        f"{ACE_STEP_DEPRECATED} ({python})" if python else ACE_STEP_DEPRECATED,
    )


def _flash_row(config: Config) -> CheckResult | None:
    """The row for a host where films take Flash, or None when ACE-Step's own rows apply."""
    if not flash_environment.is_ready():
        return None
    path = music_path_for(config.ace_step)
    if not path.generate:
        return CheckResult(
            "Music (ACE Music V1 Flash)",
            CheckStatus.WARNING,
            "Films play a bundled track, not generated music",
            render_warning(path.reason),
        )
    if path.engine != "flash":
        return None
    return CheckResult(
        "Music (ACE Music V1 Flash)",
        CheckStatus.OK,
        "Installed for this checkout; films generate their music with Flash",
        f"{flash_environment.flash_python()}, weights in {flash_environment.models_dir()}. "
        f"Starts at: {ladder_text(path)}. A take that fails steps down one rung. "
        f"Film music: {flash_environment.ATTRIBUTION_TEXT}",
    )
