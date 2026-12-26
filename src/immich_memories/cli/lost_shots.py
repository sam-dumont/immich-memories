"""Say at the end of a run which shots an Immich that did not come back cost the film."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from immich_memories.cli._helpers import print_warning
from immich_memories.generate_lost_shots import lost_shot_warnings
from immich_memories.operational_warnings import render_warning

if TYPE_CHECKING:
    from immich_memories.config.loader import Config


def warn_of_lost_shots(config: Config, attempt_dir: Path | None) -> None:
    """Print the finished run's lost shots, as its record has them."""
    from immich_memories.automation.notifications import run_completion_details

    warnings, _asset_url = run_completion_details(config, attempt_dir)
    for warning in lost_shot_warnings(warnings):
        print_warning(render_warning(warning))
