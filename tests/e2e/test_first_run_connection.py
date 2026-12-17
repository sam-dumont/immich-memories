"""A fresh install with no Immich saved: the pages point to Settings, and Settings saves it."""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest
import yaml
from playwright.sync_api import Page, expect

from tests.e2e.conftest import (
    _LAUNCH_BOOTSTRAP,
    _REPO_ROOT,
    LaunchWorkspace,
    _build_launch_environment,
    _owned_workspace,
)
from tests.e2e.fake_immich import FakeImmichServer

pytestmark = pytest.mark.e2e

# A synthetic key for the settings store's encryption; never a real secret.
SECRET_KEY = "e2e-first-run-settings-key-6c1f0b9a2d7e4853"  # noqa: S105


@pytest.fixture(scope="module")
def unconfigured_workspace(
    tmp_path_factory: pytest.TempPathFactory, fake_immich_server: FakeImmichServer
) -> Generator[LaunchWorkspace]:
    """The launch workspace with Immich left blank, as app-store packages ship it."""
    for workspace in _owned_workspace(tmp_path_factory.mktemp("unconfigured"), fake_immich_server):
        config = yaml.safe_load(workspace.config_path.read_text())
        # Absent, not blank: a key the file sets, even to "", is the file's and not Settings'.
        del config["immich"]
        workspace.config_path.write_text(yaml.safe_dump(config, sort_keys=False))
        yield workspace


@pytest.fixture(scope="module")
def unconfigured_app_url(unconfigured_workspace: LaunchWorkspace) -> Generator[str]:
    from tests.e2e.held_port import serve_on_held_port

    workspace = unconfigured_workspace
    env = _build_launch_environment(workspace.root) | {"IMMICH_MEMORIES_SECRET_KEY": SECRET_KEY}
    with serve_on_held_port(
        [
            str(_REPO_ROOT / ".venv" / "bin" / "python"),
            "-c",
            _LAUNCH_BOOTSTRAP,
            str(workspace.config_path),
            str(workspace.root / "state"),
            "fetched",
        ],
        env=env,
        cwd=_REPO_ROOT,
        log_path=workspace.log_path,
    ) as url:
        yield url


def test_the_create_page_points_to_settings_instead_of_an_alarm(
    page: Page, unconfigured_app_url: str, unconfigured_workspace: LaunchWorkspace
):
    page.goto(f"{unconfigured_app_url}/app/create", wait_until="domcontentloaded")

    link = page.get_by_role("link", name="Connect your Immich server in Settings")
    expect(link).to_be_visible(timeout=30_000)
    expect(link).to_have_attribute("href", "/app/settings")
    expect(page.get_by_text("Immich unreachable")).to_have_count(0)
    assert "Traceback" not in Path(unconfigured_workspace.log_path).read_text()


def test_settings_asks_for_the_public_url_and_confirms_the_saved_key(
    page: Page, unconfigured_app_url: str
):
    page.goto(f"{unconfigured_app_url}/app/settings", wait_until="domcontentloaded")
    section = page.get_by_role("region", name="Immich Connection")
    public_url = section.get_by_label("Public URL")
    key = section.get_by_label("API Key")

    section.get_by_label("Immich Server URL").fill("https://photos.example.com")
    expect(public_url).to_have_count(0)
    section.get_by_label("Immich Server URL").fill("http://immich_server_1:2283")
    expect(public_url).to_be_visible()
    public_url.fill("https://photos.example.com")
    key.fill("synthetic-first-run-key")
    section.get_by_role("button", name="Save Config").click()

    expect(section.get_by_text("Saved to the database")).to_be_visible(timeout=15_000)
    expect(section.get_by_role("alert")).to_have_count(0)
    expect(key).to_have_value("")
    expect(key).to_have_attribute("placeholder", "Saved - type a new key to replace it")
    saved = page.request.get(f"{unconfigured_app_url}/api/v1/connection").json()
    assert saved["public_url"] == "https://photos.example.com"
    assert saved["has_key"] is True
