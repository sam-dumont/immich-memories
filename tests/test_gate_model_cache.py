"""Everything the real-Immich gate downloads lands in the folder CI keeps between runs."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest
import yaml

from immich_memories.config.loader import Config
from immich_memories.model_acquisition import acquisition_plan
from tests.integration.immich_gate.seed import write_config

_ROOT = Path(__file__).resolve().parents[1]
_CACHED = _ROOT / ".immich-gate" / "models"


def _fetch_command() -> str:
    shown = subprocess.run(
        ["make", "-n", "immich-gate-run", "IMMICH_GATE_DATABASE=sqlite"],
        cwd=_ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.replace("\\\n", " ")
    return next(line for line in shown.splitlines() if "immich-memories models fetch" in line)


def test_the_gate_downloads_nothing_into_the_home_it_wipes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # WHY: the suite's seal points these at a scratch folder; the gate runs without it.
    # Only paths are compared here, no model is read.
    for sealed in ("IMMICH_MEMORIES_TRIAGE__ENCODER", "IMMICH_MEMORIES_FREE_TEXT__WORDNET"):
        monkeypatch.delenv(sealed, raising=False)
    gate = tmp_path / ".immich-gate"
    config = Config.from_yaml(write_config(gate / "home-v3-sqlite", "http://immich", "key"))
    for name, value in re.findall(r"(IMMICH_MEMORIES_MUSIC_DIR)=(\S+)", _fetch_command()):
        monkeypatch.setenv(name, value.replace(str(_CACHED), str(gate / "models")))

    outside = [
        item.cli_label or item.artifact.label
        for item in acquisition_plan(config)
        if not item.destination.is_relative_to(gate / "models")
    ]

    assert outside == []


def test_every_gate_job_restores_that_folder_and_renews_it_with_the_pins() -> None:
    workflow = yaml.safe_load((_ROOT / ".github/workflows/immich-gate.yml").read_text())
    fetching = [
        job
        for job in workflow["jobs"].values()
        if any(
            str(step.get("run", "")).startswith("make test-immich-gate")
            for step in job.get("steps", [])
        )
    ]
    assert len(fetching) == 2
    for job in fetching:
        (cache,) = [
            step["with"]
            for step in job["steps"]
            if step.get("with", {}).get("path") == ".immich-gate/models"
        ]
        # A restored cache is never saved again, so whatever changes what belongs in the
        # folder has to change its key.
        for source in (
            "src/immich_memories/pinned_models.py",
            "src/immich_memories/free_text/lexicon.py",
            "tests/integration/immich_gate/seed.py",
        ):
            assert (_ROOT / source).is_file()
            assert source in cache["key"]
