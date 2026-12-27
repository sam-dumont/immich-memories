"""The one rule for what counts as a request, shared by the CLI and the web client."""

from __future__ import annotations


class EmptyRequest(ValueError):
    """A request with no words: read as one, it filters nothing and films the whole library."""

    def __init__(self) -> None:
        super().__init__("Describe the film you want.")


def request_text(typed: str) -> str:
    """The request without the space around it; `EmptyRequest` when nothing is left."""
    text = typed.strip()
    if not text:
        raise EmptyRequest
    return text
