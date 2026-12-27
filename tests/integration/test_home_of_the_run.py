"""What an integration run finds as its home. `tests/test_home_seal.py` launches these."""

from __future__ import annotations

import os
from pathlib import Path

from tests.conftest import _account_home


def test_the_home_is_a_throwaway_one():
    # A folder directly under the account's home is no throwaway one either.
    assert _account_home() not in (Path.home().resolve(), Path.home().resolve().parent)
    assert "IMMICH_URL" not in os.environ


def test_the_home_is_the_one_the_launcher_chose():
    assert str(Path.home()) == os.environ["CHOSEN_HOME"]
    assert os.environ["IMMICH_URL"] == "http://127.0.0.1:9/launched"
