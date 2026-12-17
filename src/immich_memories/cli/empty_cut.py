"""What a run says when source admission left the film nothing to choose from.

The counts come from the admission's own decisions (`AdmissionDrops`); the fix named is the
setting that keeps the biggest kind, on the CLI and where the web Create page puts it.
"""

from __future__ import annotations

import sys
from typing import NoReturn

from immich_memories.analysis.corpus.admission_drops import (
    ACCEPT_ANY_PROVENANCE,
    AdmissionDrops,
    DropKind,
)
from immich_memories.cli._helpers import print_error

# What each kind of drop is, for one picture and for several.
_WHAT: dict[DropKind, tuple[str, str]] = {
    "provenance": (
        "has no camera metadata (an exported, downloaded or forwarded copy)",
        "have no camera metadata (exported, downloaded or forwarded copies)",
    ),
    "date": ("falls outside the film's dates", "fall outside the film's dates"),
    "scope": (
        "is outside the album, library or place the film asks for",
        "are outside the album, library or place the film asks for",
    ),
    "copy": (
        "is another file of a picture already in the pool",
        "are other files of pictures already in the pool",
    ),
    "too_long": (
        "is a video too long to fetch, or with no length",
        "are videos too long to fetch, or with no length",
    ),
    "hidden": ("is hidden from the Immich timeline", "are hidden from the Immich timeline"),
    "other": ("was left out for another reason", "were left out for another reason"),
}

_FIXES = {
    ACCEPT_ANY_PROVENANCE: (
        "Use --accept-any-provenance (web: Length and pictures > Accept forwarded and "
        "downloaded media) to keep them."
    ),
}


def empty_cut_message(drops: AdmissionDrops | None) -> str:
    """Why the film has no pictures: how many were found, what dropped each, and the fix."""
    if drops is None:
        return "No pictures left for this film."
    lines = [f"No pictures left for this film: {drops.found} found, {drops.total} dropped."]
    for kind, count in drops.dropped:
        one, many = _WHAT[kind]
        lines.append(f"  {count} {one if count == 1 else many}")
    if drops.fix is not None:
        lines.append(_FIXES[drops.fix])
    return "\n".join(lines)


def stop_for_empty_cut(drops: AdmissionDrops | None) -> NoReturn:
    """End a run whose pool admission emptied: a failure the reader can fix, so exit 1."""
    print_error(empty_cut_message(drops))
    sys.exit(1)
