"""Why a film's pool came back empty: what each admission rule dropped, counted.

Source admission names every picture it refuses (`validation.source_exclusion_reason`) on the
trace's `source-eligibility` pass. A run left with nothing reads those names here, folded into a
few kinds a person can act on, so the CLI and the web Create page can say "24 found, 24 dropped,
all of them copies without camera metadata" instead of "no clips".
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Literal

from immich_memories.analysis.corpus.quality import FORWARDED_COPY
from immich_memories.analysis.corpus.trace import Trace

DropKind = Literal["provenance", "date", "scope", "copy", "too_long", "hidden", "other"]

# The one setting that brings a dropped kind back. Only provenance has one: the others are
# the film's own boundaries (its dates, its album) or pictures already in the pool another way.
ACCEPT_ANY_PROVENANCE = "accept_any_provenance"

_EXACT: dict[str, DropKind] = {
    "not shot on this camera": "provenance",
    FORWARDED_COPY: "provenance",
    "outside date scope": "date",
    "missing capture time": "date",
    "outside library scope": "scope",
    "outside place scope": "scope",
    "outside exact asset membership": "scope",
    "Live Photo component": "copy",
    "not on the timeline": "hidden",
    "video duration metadata is missing": "too_long",
}
# Ties between kinds rank in this order, so the same pool always reads the same way.
_ORDER: tuple[DropKind, ...] = (
    "provenance",
    "date",
    "scope",
    "copy",
    "too_long",
    "hidden",
    "other",
)
_PREFIXES: tuple[tuple[str, DropKind], ...] = (
    ("another file of the same", "copy"),
    ("source video runs ", "too_long"),
)


def drop_kind(reason: str) -> DropKind:
    """The kind of refusal an admission reason names; anything unlisted is "other"."""
    if reason in _EXACT:
        return _EXACT[reason]
    return next((kind for prefix, kind in _PREFIXES if reason.startswith(prefix)), "other")


@dataclass(frozen=True, slots=True)
class AdmissionDrops:
    """How many pictures the film was offered, and how many each kind of refusal dropped."""

    found: int
    # (kind, count), the biggest first.
    dropped: tuple[tuple[DropKind, int], ...]

    @property
    def total(self) -> int:
        return sum(count for _kind, count in self.dropped)

    @property
    def fix(self) -> str | None:
        """The setting that keeps the biggest dropped kind, when one does."""
        if self.dropped and self.dropped[0][0] == "provenance":
            return ACCEPT_ANY_PROVENANCE
        return None

    def as_record(self) -> dict[str, Any]:
        return {
            "found": self.found,
            "dropped": [{"kind": kind, "count": count} for kind, count in self.dropped],
            "fix": self.fix,
        }


def counted_drops(found: int, reasons: Iterable[str]) -> AdmissionDrops:
    """Fold admission reasons into kinds, biggest first (ties in a fixed order)."""
    counts = Counter(drop_kind(reason) for reason in reasons)
    ranked = sorted(counts.items(), key=lambda item: (-item[1], _ORDER.index(item[0])))
    return AdmissionDrops(found=found, dropped=tuple(ranked))


def admission_drops(trace: Trace) -> AdmissionDrops | None:
    """What source admission dropped when it admitted nothing; None when it kept a picture
    or never ran."""
    passes = [p for p in trace.editorial_passes if p.name == "source-eligibility"]
    if not passes or passes[-1].kept_ids:
        return None
    last = passes[-1]
    return counted_drops(len(last.input_ids), (decision.reason for decision in last.rejected))
