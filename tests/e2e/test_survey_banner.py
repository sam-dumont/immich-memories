"""The survey banner: three calm choices, each one recorded by this app and nowhere else.

The page's own requests to the survey routes are answered here, so the launched app, which
has the survey switched off for every other test, makes no outside call either.
"""

from __future__ import annotations

import json

import pytest
from playwright.sync_api import Page, Route, expect

pytestmark = pytest.mark.e2e

_LINK = "http://localhost:8787/?v=1.0.0&ui=gui&src=app"
_CHOICE = "**/api/v1/survey/choice"


def _serve_banner(page: Page, choices: list[str]) -> None:
    def handler(route: Route) -> None:
        request = route.request
        if request.method == "POST":
            choices.append(json.loads(request.post_data or "{}")["choice"])
        body = {"show": request.method == "GET", "url": _LINK}
        route.fulfill(status=200, content_type="application/json", body=json.dumps(body))

    page.route("**/api/v1/survey", handler)
    page.route(_CHOICE, handler)


def _open(page: Page, launch_app_url: str) -> None:
    page.goto(f"{launch_app_url}/app/create", wait_until="domcontentloaded", timeout=30_000)


def test_the_banner_says_what_is_asked_and_why_and_offers_three_choices(
    page: Page, launch_app_url: str
) -> None:
    _serve_banner(page, [])
    _open(page, launch_app_url)

    banner = page.get_by_test_id("survey-banner")
    expect(banner).to_contain_text("no telemetry", timeout=30_000)
    expect(banner).to_contain_text("your IP isn't stored")
    for name in ("Take the survey", "Later", "Don't ask me again"):
        expect(banner.get_by_role("button", name=name)).to_be_visible()


@pytest.mark.parametrize(
    ("button", "choice"),
    [("Later", "later"), ("Don't ask me again", "never")],
)
def test_later_and_never_close_the_banner_and_are_recorded(
    page: Page, launch_app_url: str, button: str, choice: str
) -> None:
    choices: list[str] = []
    _serve_banner(page, choices)
    _open(page, launch_app_url)

    banner = page.get_by_test_id("survey-banner")
    # The banner hides before the browser sends the choice.
    with page.expect_response(_CHOICE):
        banner.get_by_role("button", name=button).click(timeout=30_000)

    expect(banner).to_have_count(0)
    assert choices == [choice]


def test_taking_the_survey_opens_the_link_in_a_new_tab_and_is_recorded(
    page: Page, launch_app_url: str
) -> None:
    choices: list[str] = []
    _serve_banner(page, choices)
    # The survey host is not reached from the test: the new tab's request is answered here.
    page.context.route("http://localhost:8787/**", lambda route: route.fulfill(body="survey"))
    _open(page, launch_app_url)

    banner = page.get_by_test_id("survey-banner")
    with page.context.expect_page() as opened, page.expect_response(_CHOICE):
        banner.get_by_role("button", name="Take the survey").click(timeout=30_000)

    assert opened.value.url == _LINK
    expect(banner).to_have_count(0)
    assert choices == ["taken"]
