"""A folder of the host mounted read-only: the running app reads it by itself, as its own user."""

from __future__ import annotations

import pytest

pytestmark = [pytest.mark.container]


def test_a_read_only_mount_is_read_without_anybody_asking(deployment, upgraded):
    listed = deployment.wait_for(
        lambda: (
            text if "40.0 km" in (text := deployment.cli("tracks", "list", check=False)) else None
        ),
        "the mounted recording",
    )

    assert "/tracks (only read)" in listed
    assert deployment.shell("ls -A /tracks").split() == ["2024"]
