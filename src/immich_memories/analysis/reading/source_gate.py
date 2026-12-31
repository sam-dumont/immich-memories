"""The matrix's factual screen/document gate, shared with production acquisition."""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Mapping

from immich_memories.analysis.facts.carrier_eligibility import (
    frame_is_document_like,
    personal_document,
    screen_flagged,
    screenshot_by_resolution,
)
from immich_memories.analysis.reading.annotation_lines import (
    AnnotationLineBatch,
    AssetAnnotationLine,
)

SCREEN_DOCUMENT_GATE_VERSION = "screen-document-source-gate-v1"

SCREEN_DOCUMENT_HEAD_LABELS = frozenset(
    {
        "screenshot_from_computer",
        "screenshot_from_manual",
        "table",
        "line_chart",
        "bar_chart",
        "scatter_plot",
        "flow_chart",
        "qr_code",
        "bar_code",
        "calendar",
        "page_thumbnail",
        "full_page_image",
        "logo",
        "signature",
        "engineering_drawing",
    }
)

SCREEN_DOCUMENT_TEXT = re.compile(
    r"\b(smart ?watch|screenshot|screen (displaying|showing)|phone screen|computer screen|"
    r"monitor displaying|app interface|dashboard|television|tv screen|tv show|laptop screen|"
    r"watching (a|the) (tv|screen|television)|projector screen)\b",
    re.IGNORECASE,
)


def _screen_or_document(line: AssetAnnotationLine, heads: Mapping[str, str]) -> str | None:
    """What says that this picture is of a screen or a document, or None."""
    label = heads.get("doc_docling")
    if label in SCREEN_DOCUMENT_HEAD_LABELS:
        return f"screen-docling:{label}"
    if screen_flagged(heads):
        return "screen-head"
    if line.description and SCREEN_DOCUMENT_TEXT.search(line.description):
        return "screen-text"
    return None


def screen_document_rejections(
    batch: AnnotationLineBatch,
    *,
    ocr_text_of: Callable[[str, bool], str | None] | None = None,
    protected: Collection[str] = (),
    starred: Collection[str] = (),
) -> dict[str, str]:
    """Return the established hard source exclusions in stable input order.

    An explicit owner pin (`protected`) is exempt. A star can rescue a concert with a
    screen in the background. Phone screenshots and personal papers still stay out.
    """
    rejected: dict[str, str] = {}
    for line in batch.lines:
        if line.asset_id in protected:
            continue
        heads = dict(line.heads)
        if line.asset_id not in starred and (shown := _screen_or_document(line, heads)):
            rejected[line.asset_id] = shown
        elif screenshot_by_resolution(line.text):
            rejected[line.asset_id] = "screenshot-resolution"
        elif personal_document(
            line.description or "",
            heads,
            ocr_text_of(line.asset_id, frame_is_document_like(heads)) if ocr_text_of else None,
        ):
            rejected[line.asset_id] = "personal-document"
    return rejected
