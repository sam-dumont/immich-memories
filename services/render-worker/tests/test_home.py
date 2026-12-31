"""Imports and child processes must see a throwaway home, even in integration runs."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

_HOME_AT_IMPORT = Path.home()
_STORE_AT_IMPORT = os.environ.get("IMMICH_MEMORIES_DATABASE_URL")


def test_collection_happens_in_the_disposable_home(worker_home):
    assert worker_home == _HOME_AT_IMPORT
    assert f"sqlite:///{worker_home.parent / 'store.db'}" == _STORE_AT_IMPORT
    assert Path(os.environ["XDG_CONFIG_HOME"]) == worker_home / ".config"


@pytest.mark.integration
def test_a_child_inherits_the_disposable_home(worker_home):
    assert Path.home() == worker_home
    (Path.home() / "worker-probe").write_text("worker")
    subprocess.run(
        [
            sys.executable,
            "-c",
            "from pathlib import Path; assert (Path.home() / 'worker-probe').read_text() == 'worker'",
        ],
        check=True,
    )
