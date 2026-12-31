"""Say at the end of a run which pictures asked for with `--include` stayed out, and why."""

from __future__ import annotations

from pathlib import Path

from immich_memories.cli._helpers import print_warning
from immich_memories.operations.candidate_fates import CandidateFates
from immich_memories.operations.cut_album import album_asset_ids
from immich_memories.operations.groups_in_cut import groups_in_cut


def warn_of_missing_asked_for(
    attempt_dir: Path | None, left_out_for_duration: set[str] | frozenset[str] = frozenset()
) -> None:
    """Name every picture somebody asked for that isn't in the film, with what kept it out."""
    if attempt_dir is None:
        return
    fates = CandidateFates.read(attempt_dir)
    if fates.trace is None:
        return
    shown = {*album_asset_ids(attempt_dir, None, photos_only=False)}
    shown.update(extra for group in groups_in_cut(attempt_dir) for extra in group.extra)
    for asked, kept in fates.trace.asked_for.items():
        if kept in left_out_for_duration:
            print_warning(
                f"--include {asked} is not in the film. "
                "The shot was left out to fit the requested duration."
            )
        elif kept not in shown:
            print_warning(f"--include {asked} is not in the film. {fates.describe(kept)}.")
