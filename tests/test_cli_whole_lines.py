"""A command the CLI tells someone to run comes out on one line, in a terminal and on the web page."""

from __future__ import annotations

import io
import sys
import time
from pathlib import Path

import pytest
from rich.console import Console

from immich_memories.analysis.preparation.heads import missing_encoder_message
from immich_memories.cli import _helpers
from immich_memories.web.jobs import JobRunner

COMMAND = "immich-memories models fetch"
# WHY 78: at 80 columns, a home this long broke the refusal inside the command itself.
HOME = Path("/" + "h" * 77)
REFUSAL = "Pinned DINOv2 export missing: " + missing_encoder_message(
    HOME / ".immich-memories/models/triage/dinov2-small.onnx"
)


@pytest.fixture
def piped(monkeypatch) -> io.StringIO:
    out = io.StringIO()
    # WHY: a pipe has no terminal; Rich guesses 80 columns there.
    monkeypatch.setattr(_helpers, "console", Console(file=out, width=80, force_terminal=False))
    return out


def test_rich_alone_breaks_this_refusal_inside_the_command(piped):
    _helpers.console.print(f"Error: {REFUSAL}")

    assert COMMAND not in piped.getvalue()


@pytest.mark.parametrize(
    "say", ["print_line", "print_error", "print_warning", "print_success", "print_info"]
)
def test_every_message_keeps_its_command_whole(piped, say):
    getattr(_helpers, say)(REFUSAL)

    assert COMMAND in piped.getvalue()
    assert piped.getvalue().count("\n") == 1


def test_a_message_above_the_live_progress_keeps_its_command_whole():
    from immich_memories.cli._live_display import LiveDisplay

    out = io.StringIO()
    with LiveDisplay(console=Console(file=out, width=80, force_terminal=True)) as display:
        display.print_message(REFUSAL)

    assert COMMAND in out.getvalue()


def test_the_web_page_shows_a_failed_job_s_command_whole(tmp_path):
    runner = JobRunner(tmp_path)
    child = "import sys; from immich_memories.cli._helpers import print_error; print_error(sys.argv[1]); sys.exit(1)"
    job = runner.start("cut", [sys.executable, "-c", child, REFUSAL])
    deadline = time.monotonic() + 60
    while runner.get(job.id).status == "running" and time.monotonic() < deadline:
        time.sleep(0.05)

    assert COMMAND in runner.output(job.id)
