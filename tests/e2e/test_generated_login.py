"""A server nobody set a login for: it made its own password and printed it once in its log."""

from __future__ import annotations

import os
import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Page, expect

from tests.e2e.conftest import _build_launch_environment
from tests.e2e.web_flow import evidence, served_ui

pytestmark = pytest.mark.e2e


@pytest.fixture(scope="module")
def fresh_server(tmp_path_factory, fake_immich_server) -> Iterator[tuple[str, Path]]:
    """A server nobody configured a login for, and the log its first start wrote."""
    root = tmp_path_factory.mktemp("fresh-install")
    env = _build_launch_environment(root)
    env["IMMICH_URL"] = fake_immich_server.base_url
    env["IMMICH_API_KEY"] = fake_immich_server.api_key
    # The harness turns sign-in off for every other test; this one starts it as a user gets it.
    del env["IMMICH_MEMORIES_AUTH__ENABLED"]
    log = root / "server.log"
    with served_ui(env, log) as url:
        yield url, log


@pytest.mark.feature("auth.on-by-default")
def test_a_fresh_server_says_where_its_password_is_and_the_logged_one_signs_in(
    fresh_server: tuple[str, Path], page: Page
) -> None:
    url, log = fresh_server
    page.goto(url)
    page.wait_for_url("**/app/login")
    match = re.search(r"password: (\S+)", log.read_text())
    assert match, "the first start prints the generated password in its log"
    password = match.group(1)
    expect(page.get_by_test_id("generated-login-hint")).to_be_visible()
    expect(page.get_by_text("auth reset-password")).to_be_visible()
    assert password not in page.content()
    evidence(page, "login-generated-password-hint")

    page.get_by_label("Username").fill("admin")
    page.get_by_label("Password").fill(password)
    page.get_by_role("button", name="Sign in").click()
    page.wait_for_url("**/app/create", timeout=10_000)
    expect(page.get_by_role("button", name="Sign out")).to_be_visible()


def test_the_login_page_asks_for_nothing_that_needs_a_session(
    fresh_server: tuple[str, Path], page: Page
) -> None:
    """Signed out, every /api answer is a 401 and the console says so: the page asks for none."""
    url, _log = fresh_server
    refused: list[str] = []
    page.on(
        "response",
        lambda response: (
            refused.append(response.url.removeprefix(url)) if response.status == 401 else None
        ),
    )
    page.goto(f"{url}/app/login", wait_until="networkidle")

    expect(page.get_by_role("button", name="Sign in")).to_be_visible()
    assert refused == []


_LONG_NAME = "a-household-account-with-a-long-name"
_PASSWORD = "made-up-password-1"  # noqa: S105
_WIDTHS = (320, 360, 390, 640, 1280)


@pytest.fixture(scope="module")
def long_name_server(tmp_path_factory, fake_immich_server) -> Iterator[str]:
    root = tmp_path_factory.mktemp("long-name")
    env = _build_launch_environment(root)
    env["IMMICH_URL"] = fake_immich_server.base_url
    env["IMMICH_API_KEY"] = fake_immich_server.api_key
    env["IMMICH_MEMORIES_SERVER__ENABLE_DEMO_MODE"] = "true"  # the header's widest state
    env["IMMICH_MEMORIES_AUTH__ENABLED"] = "true"
    env["IMMICH_MEMORIES_AUTH__PROVIDER"] = "basic"
    env["IMMICH_MEMORIES_AUTH__USERNAME"] = _LONG_NAME
    env["IMMICH_MEMORIES_AUTH__PASSWORD"] = _PASSWORD
    with served_ui(env, root / "server.log") as url:
        yield url


def _frames(page: Page, name: str) -> None:
    """The header in both colour schemes, when UX_EVIDENCE_DIR is set."""
    target = os.environ.get("UX_EVIDENCE_DIR")
    if not target:
        return
    Path(target).mkdir(parents=True, exist_ok=True)
    for scheme in ("light", "dark"):
        page.emulate_media(color_scheme=scheme)
        page.locator("header").last.screenshot(path=str(Path(target) / f"{name}-{scheme}.png"))
    page.emulate_media(color_scheme="light")


@pytest.mark.parametrize("locale", ["en-US", "pt-PT", "fr-FR", "ja-JP"])
@pytest.mark.parametrize("width", _WIDTHS)
def test_the_signed_in_header_fits_a_phone_with_sign_out_on_one_line(
    browser: Browser, long_name_server: str, width: int, locale: str
) -> None:
    """Sign out never wraps and the theme switch keeps its size, in the longest translations."""
    with browser.new_context(viewport={"width": width, "height": 800}, locale=locale) as phone:
        page = phone.new_page()
        page.goto(f"{long_name_server}/app/login")
        page.get_by_label(re.compile("Username|Nom d.utilisateur|Utilizador|ユーザー", re.I)).fill(
            _LONG_NAME
        )
        page.locator("input[type=password]").fill(_PASSWORD)
        page.locator("form button[type=submit]").click()
        page.wait_for_url("**/app/create", timeout=10_000)

        sign_out = page.locator("header form[action='/logout'] button")
        expect(sign_out).to_be_visible()
        _frames(page, f"rc4-header-{width}-{locale}")
        lines = sign_out.evaluate(
            "e => { const r = document.createRange(); r.selectNodeContents(e.querySelector('span'));"
            " return new Set([...r.getClientRects()].map(x => Math.round(x.top))).size; }"
        )
        assert lines <= 1, f"Sign out wraps onto {lines} lines at {width}px in {locale}"
        boxes = [button.bounding_box() for button in page.locator("header button").all()]
        assert all(
            box and box["width"] >= 28 and box["height"] >= 28 and box["x"] + box["width"] <= width
            for box in boxes
        ), boxes
        assert page.evaluate("() => document.documentElement.scrollWidth") <= width
