"""The CI mirror survives two merges at once and a reply GitHub cut short.

Both failed on main in December 2026: two runs force-pushed the mirror's main within seconds
of each other, and `gh api` got half a reply to the pending status it had just posted.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
MIRROR = yaml.safe_load((ROOT / ".github/workflows/mirror.yml").read_text())


def _run_of(name: str) -> str:
    steps = MIRROR["jobs"]["mirror"]["steps"]
    return next(step["run"] for step in steps if step.get("name") == name)


def _post_status(tmp_path: Path, *, failures: int) -> tuple[int, int]:
    """Run the workflow's own shell with a `gh` that fails first; its exit code and the calls."""
    calls = tmp_path / "calls"
    calls.touch()
    # WHY: replaces the GitHub CLI and the wait between attempts.
    for name, body in {
        "gh": f'echo x >> "{calls}"; [ "$(wc -l < "{calls}")" -gt {failures} ]',
        "sleep": "true",
    }.items():
        command = tmp_path / name
        command.write_text(f"#!/bin/sh\n{body}\n")
        command.chmod(0o755)
    done = subprocess.run(
        ["bash", "-e", "-c", _run_of("Set pending status")],
        env={
            "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
            "GITHUB_REPOSITORY": "owner/repo",
            "SHA": "0" * 40,
        },
        check=False,
        capture_output=True,
    )
    return done.returncode, len(calls.read_text().splitlines())


def test_mirror_runs_take_turns_and_none_is_dropped() -> None:
    assert MIRROR["concurrency"] == {
        "group": "mirror",
        "queue": "max",
        "cancel-in-progress": False,
    }


@pytest.mark.parametrize(
    ("failures", "expected"),
    [(0, (0, 1)), (1, (0, 2)), (9, (1, 3))],
    ids=["answered", "cut short once", "refused every time"],
)
def test_the_pending_status_is_asked_for_again_but_a_real_refusal_fails(
    tmp_path: Path, failures: int, expected: tuple[int, int]
) -> None:
    assert _post_status(tmp_path, failures=failures) == expected


def test_the_gpu_run_is_requested_once() -> None:
    dispatch = _run_of("Trigger integration tests")

    assert dispatch.count("gh api") == 1
    assert "for " not in dispatch
