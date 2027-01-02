"""Say at the end of a run which pictures asked for with `--include` stayed out, and why."""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path

from immich_memories.api.immich import ImmichNotFoundError
from immich_memories.api.models import ID_PATTERN, Asset
from immich_memories.cli._helpers import print_warning
from immich_memories.operations.candidate_fates import CandidateFates
from immich_memories.operations.cut_album import album_asset_ids
from immich_memories.operations.groups_in_cut import groups_in_cut
from immich_memories.timeperiod import DateRange


def _outside_pool(
    asset_id: str, lookup: Callable[[str], Asset], date_range: DateRange | None
) -> str | None:
    # Unlike ids from Immich, --include is free text and goes into a request path.
    if not re.fullmatch(ID_PATTERN, asset_id):
        return None
    try:
        picture = lookup(asset_id)
    except ImmichNotFoundError:
        picture = None
    except Exception:
        # A failed lookup must never fail a finished film.
        return None
    if picture is None or picture.is_trashed:
        return "It was deleted, or this account can't see it"
    taken = picture.local_taken_at
    if date_range is not None and not date_range.contains(taken):
        return f"It was taken on {taken.date()}, outside this film"
    return None


def warn_of_missing_asked_for(
    attempt_dir: Path | None,
    left_out_for_duration: set[str] | frozenset[str] = frozenset(),
    *,
    lookup: Callable[[str], Asset] | None = None,
    date_range: DateRange | None = None,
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
            reason = fates.describe(kept)
            if reason == fates.fallback and lookup is not None:
                reason = _outside_pool(asked, lookup, date_range) or reason
            print_warning(f"--include {asked} is not in the film. {reason}.")
