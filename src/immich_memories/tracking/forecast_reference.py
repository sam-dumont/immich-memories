"""Choose measured phase budgets without exposing configured service addresses."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

from immich_memories.tracking.span_progress import SpanPlan
from immich_memories.tracking.timing import Collector, Span

# A preparation span's attribute: the pictures its run still owed a fact when it started.
OWED = "owed"

RENDER_PHASES = {
    "render.clip_extraction": "download",
    "render.assembly": "assembly",
    "render.music": "music",
    "render.playback_check": "check",
    "delivery": "upload",
}


def execution_profile(
    config, *, resolution: str | None = None, output_format: str | None = None
) -> dict:
    """Only categorical execution settings; no names, credentials or service URLs."""
    import platform

    return {
        "tier": config.tier,
        "worker": config.render.enabled,
        "machine": platform.machine(),
        "system": platform.system(),
        "resolution": config.output.resolution if resolution in {None, "auto"} else resolution,
        "format": {"mp4": "h264"}.get(output_format or "", output_format or config.output.codec),
        "quality": config.output.quality,
    }


def render_durations(
    history: Collector | None, *, items: int | None = None
) -> dict[str, float | None]:
    """Include playback validation and delivery; absent timings stay unknown."""
    spans = (
        [
            replace(span, name=RENDER_PHASES[span.name])
            for span in history.spans
            if span.name in RENDER_PHASES
        ]
        if history
        else []
    )
    measured = SpanPlan(spans, items=items)
    return {key: measured.weights.get(key) for key in RENDER_PHASES.values()}


def stage_plan(
    spans: Sequence[Span], *, pictures: int | None, owed: int | None, model_reader: bool
) -> SpanPlan | None:
    """A reference run's cut stages, charged for the work this run still owes (#3210).

    Preparation costs per picture still owed, so a period the store already holds costs
    nothing; a reference that did not record what it owed gives no rate for owed pictures. A model cut's
    selection pays for the readings and checks its draft reaches, which no count made before
    the draft can name, so it stays unknown; a no-model cut's selection scales by pictures.
    A phase left out of the plan has no budget, which the forecast shows as unknown.
    """
    analysis = [span for span in spans if span.name.startswith("stage.analysis.")]
    selection = [span for span in spans if span.name.startswith("stage.selection.")]
    kept = []
    rated = all(span.attributes.get(OWED, 0) > 0 for span in analysis)
    if analysis and owed == 0:
        kept += [replace(span, duration=0.0, items=None) for span in analysis]
    elif analysis and owed and rated:
        kept += [
            replace(span, duration=span.duration * owed / span.attributes[OWED], items=None)
            for span in analysis
        ]
    if not model_reader:
        kept += [
            replace(span, duration=span.duration * pictures / span.items, items=None)
            if pictures and span.items
            else span
            for span in selection
        ]
    return SpanPlan(kept) if kept else None
