"""A command in a preflight row's details prints whole on one line, at any terminal width."""

from __future__ import annotations

import io
from unittest.mock import patch

from rich.console import Console

from immich_memories.cli import _helpers, config_cmd
from immich_memories.preflight import CheckResult, CheckStatus

COMMAND = "immich-memories models fetch --laya --force"


def _printed_preflight(rows: list[CheckResult], *, width: int, verbose: bool = False) -> str:
    out = io.StringIO()
    narrow = Console(file=out, width=width, force_terminal=False)
    with (
        # WHY: the real checks reach Immich, an LLM and the GPU; the printed rows are the subject.
        patch("immich_memories.preflight.run_preflight_checks", return_value=rows),
        # WHY: the suite pins every console to 200 columns; the test needs a narrow terminal.
        patch.object(config_cmd, "console", narrow),
        patch.object(_helpers, "console", narrow),
    ):
        config_cmd._run_preflight(object(), verbose=verbose)
    return out.getvalue()


def test_a_command_in_the_details_is_not_folded_at_a_narrow_width():
    rows = [
        CheckResult(
            "Laya",
            CheckStatus.WARNING,
            "checkpoint missing",
            f"The checkpoint is gone; run `{COMMAND}` to fetch it again.",
        )
    ]

    output = _printed_preflight(rows, width=50)

    assert any(COMMAND in line for line in output.splitlines())


def test_ok_rows_keep_their_details_out_without_verbose():
    rows = [CheckResult("Fine", CheckStatus.OK, "all good", "internal detail")]

    assert "internal detail" not in _printed_preflight(rows, width=50)
    assert "internal detail" in _printed_preflight(rows, width=50, verbose=True)
