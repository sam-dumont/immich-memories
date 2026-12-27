"""An integration run gets a throwaway home too, unless a suite named here needs the account's."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from tests import home_seal
from tests.conftest import _account_home

REPO = Path(__file__).resolve().parents[1]
PROBE = "tests/integration/test_home_of_the_run.py"


def _run(probe: str, home: Path, *options: str) -> subprocess.CompletedProcess[str]:
    # The probes only look at the environment, so a broken seal fails here and writes nothing.
    env = os.environ | {
        "HOME": str(home),
        "CHOSEN_HOME": str(home),
        "IMMICH_URL": "http://127.0.0.1:9/launched",
    }
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-m", "integration", "-p", "no:cacheprovider"]
        + [*options, f"{PROBE}::{probe}"],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


@pytest.mark.parametrize("options", [(), ("-n", "1")], ids=["one process", "xdist worker"])
def test_an_integration_run_leaves_the_accounts_home(options: tuple[str, ...]):
    done = _run("test_the_home_is_a_throwaway_one", _account_home(), *options)

    assert done.returncode == 0, done.stdout


def test_a_module_beside_one_that_needs_the_account_still_leaves_its_home():
    # A container test file is named, and `-m integration` runs none of its tests.
    beside = "tests/container/test_upgrade.py"

    done = _run("test_the_home_is_a_throwaway_one", _account_home(), beside)

    assert done.returncode == 0, done.stdout


def test_a_home_the_launcher_chose_is_kept(tmp_path: Path):
    # The Immich gates and the GPU runner seed a home and point the run at it.
    done = _run("test_the_home_is_the_one_the_launcher_chose", tmp_path)

    assert done.returncode == 0, done.stdout


@pytest.mark.parametrize(
    ("selected", "stays"),
    [
        ("tests/integration/titles", False),
        ("tests/integration/photos/test_photo_renderer_real.py", False),
        ("tests/integration/photos/test_render_real.py", True),
        ("tests/integration/photos", True),
        ("tests/integration", True),
        ("tests/container/test_upgrade.py", True),
    ],
)
def test_the_accounts_home_stays_only_when_a_named_suite_is_selected(selected: str, stays: bool):
    account = _account_home()

    assert home_seal.stays_in_the_accounts_home([REPO / selected], account, account) is stays


def test_only_the_named_files_of_a_mixed_folder_see_the_account():
    photos = REPO / "tests/integration/photos"

    assert home_seal.needs_the_account(photos / "test_render_real.py")
    assert not home_seal.needs_the_account(photos / "test_photo_renderer_real.py")


def test_the_named_files_are_exactly_those_that_read_the_accounts_config():
    # The Immich gates read a config too: the one in the home their launcher seeded.
    gates = {"immich_gate", "native_sharing"}
    reads = re.compile(r"get_default_path\(\)|requires_immich|has_immich\(")
    integration = REPO / "tests" / "integration"
    reading = {
        path.relative_to(REPO).as_posix()
        for path in integration.rglob("test_*.py")
        if path.relative_to(integration).parts[0] not in gates and reads.search(path.read_text())
    }

    assert reading == set(home_seal.READS_THE_ACCOUNTS_CONFIG)


def test_downloads_stay_reachable_from_a_throwaway_home(tmp_path: Path):
    env = home_seal.download_folders(tmp_path, {"HF_HOME": "/elsewhere"})

    assert "HF_HOME" not in env
    assert env["ACESTEP_CHECKPOINTS_DIR"] == str(tmp_path / ".cache/ace-step/checkpoints")
