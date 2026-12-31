"""The exact inputs a cut's render used, kept beside its plan so a later render reuses them.

A finished cut's clips carry what the pipeline certified while choosing them (a Live Photo's
manifest, a source's measured duration). Rebuilding those later would mean re-running the
projection or quietly rendering a Live Photo as a still. So the cut writes them once, and a
revision renders from the same objects with only its own edits on top.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import MISSING, asdict, dataclass, fields
from pathlib import Path
from typing import Any

from immich_memories.analysis.runtime.plan import EditorialSelection
from immich_memories.analysis.stories.banked_facts import CUT_RECORD_NAME
from immich_memories.api.models import VideoClipInfo
from immich_memories.processing.dated_values import decode_dated, encode_dated
from immich_memories.security import write_secret_file

RENDER_INPUTS_FILE = "render-inputs.private.json"
_FORMAT = "editorial-render-inputs-v1"


@dataclass(frozen=True)
class RenderInputs:
    clips: tuple[VideoClipInfo, ...]
    selections: tuple[EditorialSelection, ...]
    segments: dict[str, tuple[float, float]]
    binding: dict[str, Any]
    # Which way the cut's canvas was turned; None for a cut made before it was kept.
    orientation: str | None = None


def write_render_inputs(
    attempt_dir: Path,
    clips: Sequence[VideoClipInfo],
    selections: Sequence[EditorialSelection],
    segments: Mapping[str, tuple[float, float]],
    binding: Mapping[str, Any],
    *,
    orientation: str | None = None,
) -> None:
    """Keep what the render of this cut will read, private like the rest of the attempt."""
    record = {
        "format": _FORMAT,
        "clips": [clip.model_dump(mode="json", by_alias=True) for clip in clips],
        "selections": [_selection_row(selection) for selection in selections],
        "segments": {key: list(value) for key, value in segments.items()},
        "binding": dict(binding),
        "orientation": orientation,
    }
    write_secret_file(Path(attempt_dir) / RENDER_INPUTS_FILE, json.dumps(record, indent=2))


def _selection_row(selection: EditorialSelection) -> dict[str, Any]:
    """The selection without what is at its default, so that an older version, which refuses a
    field it doesn't know, still renders a cut that doesn't use what is new."""
    plain = {field.name: field.default for field in fields(selection)}
    # A row without speech is one from before a cut kept it.
    plain["speech"] = MISSING
    return {name: value for name, value in asdict(selection).items() if value != plain[name]}


class CutFromNewerVersion(ValueError):
    """The cut holds what only a newer version can render."""


def read_render_inputs(attempt_dir: Path) -> RenderInputs | None:
    """The render inputs this cut kept, or None for a cut made before they were kept.

    A cut a newer version made raises `CutFromNewerVersion` when it holds more than this one reads.
    """
    path = Path(attempt_dir) / RENDER_INPUTS_FILE
    if not path.is_file():
        return None
    record = json.loads(path.read_text())
    if record.get("format") != _FORMAT:
        return None
    rows = record["selections"]
    if any("speech" not in row for row in rows):
        heard = _carrier_speech(Path(attempt_dir))
        rows = [{"speech": heard.get(row["asset_id"], ())} | row for row in rows]
    known = {field.name for field in fields(EditorialSelection)}
    if any(row.keys() - known for row in rows):
        raise CutFromNewerVersion(
            "This cut was made by a newer version of Immich Memories, and this version can't "
            "render it. Make the film again here, or render the cut with the newer version."
        )
    return RenderInputs(
        clips=tuple(VideoClipInfo.model_validate(row) for row in record["clips"]),
        selections=tuple(EditorialSelection(**row) for row in rows),
        segments={key: (float(a), float(b)) for key, (a, b) in record["segments"].items()},
        binding=record["binding"],
        orientation=record.get("orientation"),
    )


def _carrier_speech(attempt_dir: Path) -> dict[str, Any]:
    """The speech each carrier of the cut's plan heard, for a cut kept before selections held it."""
    try:
        plan = json.loads((attempt_dir / CUT_RECORD_NAME).read_text())
    except (OSError, ValueError):
        return {}
    carriers = plan.get("carriers") if isinstance(plan, dict) else None
    return {
        row["asset_id"]: row["speech_regions"]
        for row in carriers or ()
        if isinstance(row, dict) and "asset_id" in row and row.get("speech_regions")
    }


CUT_TITLES_FILE = "cut-titles.private.json"


@dataclass(frozen=True)
class CutTitles:
    """What `generate` decided about the film's title and memory when it made the cut."""

    title: str | None
    subtitle: str | None
    source: str | None
    preset_params: dict[str, Any]


def write_cut_titles(
    attempt_dir: Path,
    *,
    title: str | None,
    subtitle: str | None,
    source: Any,
    preset_params: Mapping[str, Any],
) -> None:
    """Keep the title the cut was given and its memory parameters, for a render made later."""
    record = {
        "title": title,
        "subtitle": subtitle,
        "source": getattr(source, "value", source),
        "preset_params": encode_dated(dict(preset_params)),
    }
    write_secret_file(Path(attempt_dir) / CUT_TITLES_FILE, json.dumps(record, indent=2))


def read_cut_titles(attempt_dir: Path) -> CutTitles | None:
    """The cut's titles, or None for a cut made before they were kept."""
    try:
        record = json.loads((Path(attempt_dir) / CUT_TITLES_FILE).read_text())
    except (OSError, ValueError):
        return None
    return CutTitles(
        title=record.get("title"),
        subtitle=record.get("subtitle"),
        source=record.get("source"),
        preset_params=decode_dated(record.get("preset_params") or {}),
    )
