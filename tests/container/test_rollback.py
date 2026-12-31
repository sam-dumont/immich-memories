"""Try a candidate on a released store, go back in place when safe, then test its backup."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import pytest

from immich_memories.db.migrate import oldest_compatible_revision, revision_lineage
from tests.container.deployment import (
    APP,
    APP_HOME,
    COMPOSE_FILE,
    Deployment,
    DeploymentError,
    copy_tree,
    parse_counts,
)
from tests.store.legacy_home import write_legacy_home

pytestmark = [pytest.mark.container]


def _final_image() -> str:
    pin = re.search(
        r"image: (\S+:)\$\{IMMICH_MEMORIES_VERSION:-(\d+\.\d+\.\d+)\}", COMPOSE_FILE.read_text()
    )
    assert pin, "docker-compose.yml must pin the final release"
    return pin[1] + pin[2]


def _copies(app: Deployment) -> list[str]:
    suffix = "dump" if app.postgres else "db"
    return app.shell(
        f"for file in {APP_HOME}/backups/before-upgrade-*.{suffix}; do "
        'if test -s "$file"; then echo "$file"; fi; done'
    ).splitlines()


def _backup(app: Deployment, counts: dict[str, int]) -> str:
    copies = _copies(app)
    assert len(copies) == 1, f"Expected one before-upgrade copy, found {copies}"
    backup = copies[0]
    manifest = json.loads(app.shell(f"cat {backup}.manifest.json"))
    assert manifest["counts"] == counts
    return backup


def _store(app: Deployment, *args: str) -> str:
    """Run the store CLI with the app stopped, as the rollback instructions do."""
    return app.compose("run", "--rm", "-T", APP, "immich-memories", "store", *args)


def _revision(status: str) -> str:
    revision = re.search(r"^Revision:  (.+?) \(", status, re.MULTILINE)
    assert revision, status
    return revision[1]


def _go_back(app: Deployment, before: str, upgraded: str, backup: str) -> None:
    # Since 1.2.1 the release can keep using a store if it knows the promised revision.
    if oldest_compatible_revision() in revision_lineage(_revision(before)):
        app.up()
        returned = app.cli("store", "status")
        assert "upgraded by a newer version" in returned
        assert _revision(returned) == _revision(upgraded)
        assert parse_counts(returned) == parse_counts(before)
        app.compose("stop", APP)
    else:
        app.compose("up", "-d", APP)
        app.wait_for(lambda: "Nothing was changed" in app.logs(), "refusal of the newer store")
        app.compose("stop", APP)
        assert f"store restore --from {backup} --force" in app.logs()

    # Even a compatible release must refuse to discard newer data without --force.
    with pytest.raises(DeploymentError, match="a newer version upgraded the store"):
        _store(app, "restore", "--from", backup)


def test_upgrade_and_rollback_on_the_same_volume(tmp_path: Path):
    final = _final_image()
    candidate = os.environ["IMMICH_MEMORIES_CONTAINER_IMAGE"]
    backend = os.environ.get("IMMICH_MEMORIES_CONTAINER_DATABASE", "sqlite")
    app = Deployment(image=final, backend=backend, root=tmp_path / "project")
    legacy = write_legacy_home(tmp_path / "legacy" / "home")
    app.write()
    copy_tree(tmp_path / "legacy" / "Videos" / "Memories", app.output_dir)
    try:
        app.seed_volume(legacy)
        app.up()
        app.compose("stop", APP)
        before = _store(app, "status")
        assert "(at head)" in before
        assert f"Backend:   {backend}" in before
        counts = parse_counts(before)
        for table in ("people", "pipeline_runs", "owner_edits"):
            assert counts[table] > 0

        app.change_image(candidate)
        # Right after a release the Compose pin and this build can share a schema.
        pending = _store(app, "status")
        assert _revision(pending) == _revision(before)
        app.up()
        if "(at head)" in pending:
            assert not _copies(app)
            app.compose("stop", APP)
            assert _revision(_store(app, "status")) == _revision(before)
            app.change_image(final)
            app.up()
            assert parse_counts(app.cli("store", "status")) == counts
            pytest.skip(
                "The final and the candidate share a schema. Restart checked, no migration."
            )
        backup = _backup(app, counts)

        # The candidate can still be importing the mounted GPX after it reports healthy.
        app.compose("stop", APP)
        upgraded = _store(app, "status")
        assert "(at head)" in upgraded
        assert _revision(upgraded) != _revision(before)
        assert counts.items() <= parse_counts(upgraded).items()

        app.change_image(final)
        _go_back(app, before, upgraded, backup)
        # Only the candidate's read-only status knows about all the new tables.
        app.change_image(candidate)
        after = _store(app, "status")
        assert _revision(after) == _revision(upgraded)
        assert parse_counts(after) == parse_counts(upgraded)

        app.change_image(final)
        _store(app, "restore", "--from", backup, "--force")
        app.up()
        restored = app.cli("store", "status")
        assert _revision(restored) == _revision(before)
        assert parse_counts(restored) == counts
    finally:
        app.down()
