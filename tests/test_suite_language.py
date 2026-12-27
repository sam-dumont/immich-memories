"""The suite speaks English on every machine, whatever language its shell or its Mac is set to."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from immich_memories.i18n import detect_system_locale

REPO = Path(__file__).resolve().parents[1]
_ASK = "from immich_memories.i18n import detect_system_locale; print(detect_system_locale())"


def test_the_app_and_the_processes_a_test_starts_speak_english():
    child = subprocess.run([sys.executable, "-c", _ASK], capture_output=True, text=True, check=True)

    assert detect_system_locale() == "en"
    assert child.stdout.strip() == "en"


@pytest.mark.parametrize(
    "shell",
    [
        {"LC_ALL": "fr_FR.UTF-8", "LANG": "fr_FR.UTF-8"},
        {"LC_MESSAGES": "de_DE.UTF-8"},
        {"LANGUAGE": "nl:fr"},
        # A background job has none of them, and the app then asks macOS.
        {},
    ],
    ids=["french", "german messages", "a list of languages", "none"],
)
def test_the_shells_own_language_does_not_reach_a_test(shell: dict[str, str]):
    named = ("LANG", "LANGUAGE")
    env = {k: v for k, v in os.environ.items() if k not in named and not k.startswith("LC_")}
    asked = test_the_app_and_the_processes_a_test_starts_speak_english.__name__

    done = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-n0", "-p", "no:cacheprovider"]
        + [f"{Path(__file__).relative_to(REPO)}::{asked}"],
        cwd=REPO,
        env=env | shell,
        capture_output=True,
        text=True,
        timeout=120,
    )

    assert done.returncode == 0, done.stdout
