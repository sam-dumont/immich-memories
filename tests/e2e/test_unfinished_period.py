"""A film of a period not over yet is made only when asked, for that one film (#3185).

Each place the web client can start a film (the create form, the render panel, the free-text
panel) shows the refusal with an unticked "Make it anyway" box. Ticking it sends the override
with the next request only, and a reload never brings it back ticked. On the create form the
box belongs to the very request that was refused: another film is never offered it.
"""

from __future__ import annotations

import json
import os
import re
import time
from datetime import date
from pathlib import Path

import pytest
from playwright.sync_api import Page, Request, expect

from tests.e2e.fake_library import MONTH, YEAR
from tests.e2e.web_flow import contact_sheet, render, wait_for_the_film

pytestmark = pytest.mark.e2e

MAKE_IT_ANYWAY = "Make it anyway: this period isn’t over, the film will stop at today"


@pytest.fixture
def mid_fixture_month(launch_workspace):
    """Stand the calendar in the middle of the fixture month, so its film is refused.

    The launch server is shared by the session, so the clock goes back afterwards.
    """
    from tests.e2e.fake_automation import CLOCK_FILE

    clock = launch_workspace.root / "state" / CLOCK_FILE
    clock.parent.mkdir(parents=True, exist_ok=True)
    before = clock.read_text() if clock.is_file() else None
    clock.write_text(date(YEAR, MONTH, 20).isoformat())
    yield
    if before is None:
        clock.unlink(missing_ok=True)
    else:
        clock.write_text(before)


def _evidence(part, name: str) -> None:
    """A screenshot of one part of the page under UX_EVIDENCE_DIR, when it is set.

    The page scrolls inside its own frame, so a full-page shot stops at the viewport.
    """
    target = os.environ.get("UX_EVIDENCE_DIR")
    if target:
        Path(target).mkdir(parents=True, exist_ok=True)
        part.screenshot(path=str(Path(target) / f"{name}.png"))


def _note(page: Page, within=None):
    return (within or page).get_by_role("region", name="Period not over yet")


def _posted(page: Page, ending: str):
    """Wait for the browser's next POST to an API path ending so while the block runs."""
    return page.expect_request(
        lambda request: request.method == "POST" and request.url.endswith(ending)
    )


def _override(request: Request) -> bool:
    return bool(request.post_data_json.get("allow_unfinished_period"))


def _monthly_brief(page: Page, launch_app_url: str) -> None:
    page.goto(f"{launch_app_url}/app/create", wait_until="domcontentloaded", timeout=30_000)
    page.get_by_text("Monthly Highlights", exact=True).click()
    page.get_by_label("Year", exact=True).fill(str(YEAR))
    page.get_by_label("Month", exact=True).select_option(str(MONTH))
    page.get_by_text("Length and pictures").click()
    # WHY two minutes: a cut over its budget cannot be rendered as cut (`web_flow.cut_month`).
    page.get_by_label("Length in minutes", exact=False).fill("2")


@pytest.mark.feature("scope.unfinished-period")
def test_create_and_render_make_a_period_not_over_only_when_asked_each_time(
    page, launch_app_url, mid_fixture_month
):
    _monthly_brief(page, launch_app_url)
    with _posted(page, "/api/v1/cuts") as first:
        page.get_by_role("button", name="Cut", exact=True).click()
    assert not _override(first.value)

    note = _note(page)
    expect(note).to_be_visible(timeout=120_000)
    box = note.get_by_label(MAKE_IT_ANYWAY)
    expect(box).not_to_be_checked()
    _evidence(note, "unfinished-period-create")

    # Ticked, then the page reloaded: the refused cut comes back, the box does not.
    box.check()
    page.reload(wait_until="domcontentloaded")
    expect(_note(page)).to_be_visible(timeout=30_000)
    expect(_note(page).get_by_label(MAKE_IT_ANYWAY)).not_to_be_checked()

    _monthly_brief(page, launch_app_url)
    _note(page).get_by_label(MAKE_IT_ANYWAY).check()
    with _posted(page, "/api/v1/cuts") as allowed:
        page.get_by_role("button", name="Cut", exact=True).click()
    assert _override(allowed.value)
    page.wait_for_url("**/app/runs/**", timeout=240_000)
    expect(contact_sheet(page).first).to_be_visible(timeout=30_000)

    # The cut's override is not the film's: its render is refused until asked again.
    panel = page.get_by_role("region", name="Render")
    with _posted(page, "/renders") as refused:
        render(page, resolution="720p")
    assert not _override(refused.value)
    expect(_note(panel)).to_be_visible(timeout=60_000)
    render_box = _note(panel).get_by_label(MAKE_IT_ANYWAY)
    expect(render_box).not_to_be_checked()
    _evidence(_note(panel), "unfinished-period-render")

    render_box.check()
    with _posted(page, "/renders") as made:
        panel.get_by_role("button", name="Render", exact=True).click()
    assert _override(made.value)
    # The refused job gives way to the new one, which carries the override on its command.
    expect(_note(panel)).to_have_count(0, timeout=30_000)
    expect(panel.get_by_text("--allow-unfinished-period", exact=False).first).to_be_visible()
    wait_for_the_film(page, timeout=240_000)

    # A reload, then a re-render: asked again, unticked.
    page.reload(wait_until="domcontentloaded")
    with _posted(page, "/renders") as again:
        render(page, resolution="720p")
    assert not _override(again.value)
    expect(_note(panel)).to_be_visible(timeout=60_000)
    expect(_note(panel).get_by_label(MAKE_IT_ANYWAY)).not_to_be_checked()


@pytest.mark.feature("scope.unfinished-period")
def test_make_it_anyway_never_reaches_another_film(page, launch_app_url, mid_fixture_month):
    _monthly_brief(page, launch_app_url)
    page.get_by_role("button", name="Cut", exact=True).click()
    expect(_note(page)).to_be_visible(timeout=120_000)

    # The plain reason stands where the log was; the log is one click away.
    panel = page.get_by_role("region", name="Progress")
    expect(panel.get_by_role("alert")).to_contain_text("is not over yet: its film can be made from")
    expect(panel.locator("pre")).to_be_hidden()
    panel.get_by_text("Log", exact=True).click()
    expect(panel.locator("pre")).to_contain_text("--allow-unfinished-period")

    # Reloaded, the form asks for the refused film again, so the offer still fits it.
    page.reload(wait_until="domcontentloaded")
    box = _note(page).get_by_label(MAKE_IT_ANYWAY)
    expect(box).to_be_visible(timeout=30_000)
    month = page.get_by_label("Month", exact=True)
    expect(month).to_have_value(str(MONTH))
    box.check()

    month.select_option(str(MONTH - 1))
    expect(_note(page)).to_have_count(0)
    # WHY: the other film's cut is not the point, only what the page asks for it.
    page.route(
        "**/api/v1/cuts",
        lambda route: route.fulfill(status=400, json={"detail": "The test stops the cut here."}),
    )
    with _posted(page, "/api/v1/cuts") as other:
        page.get_by_role("button", name="Cut", exact=True).click()
    assert other.value.post_data_json["month"] == MONTH - 1
    assert not _override(other.value)

    # The refused request once more: offered again, and never still ticked.
    month.select_option(str(MONTH))
    expect(box).not_to_be_checked()
    page.get_by_text("Length and pictures").click()
    page.get_by_label("Length in minutes", exact=False).fill("3")
    expect(_note(page)).to_have_count(0)


@pytest.mark.feature("scope.unfinished-period")
@pytest.mark.parametrize("touch", ["none", "selected", "left"])
def test_the_refused_form_comes_back_only_into_a_form_nobody_touched(
    page, launch_app_url, mid_fixture_month, touch
):
    _monthly_brief(page, launch_app_url)
    page.get_by_role("button", name="Cut", exact=True).click()
    expect(_note(page)).to_be_visible(timeout=120_000)

    # WHY: holds the server's answer about the refused cut until the form was touched, or not.
    refused_job = re.compile(r"/api/v1/jobs/[0-9a-f]{32}$")
    held = []
    page.route(refused_job, lambda route: held.append(route))
    with page.expect_request(refused_job):
        page.reload(wait_until="domcontentloaded")
    year = page.get_by_label("Year", exact=True)
    expect(year).to_be_visible(timeout=30_000)
    fresh = year.input_value()
    assert fresh != str(YEAR)
    if touch != "none":
        year.select_text()
    if touch == "left":
        year.blur()
    for route in held:
        route.continue_()
    expect(page.get_by_role("region", name="Progress")).to_be_visible()

    if touch == "none":
        expect(year).to_have_value(str(YEAR))
    else:
        expect(year).to_have_value(fresh)
        expect(_note(page)).to_have_count(0)
        # The same request asked again is the refused one, so it is offered again.
        if touch == "selected":
            page.keyboard.insert_text(str(YEAR))
        else:
            year.fill(str(YEAR))
        expect(year).to_have_value(str(YEAR))
        page.get_by_label("Month", exact=True).select_option(str(MONTH))
        page.get_by_text("Length and pictures").click()
        page.get_by_label("Length in minutes", exact=False).fill("2")
    expect(_note(page).get_by_label(MAKE_IT_ANYWAY)).not_to_be_checked()


SENTENCE = "our cat this year"
_ASK_JOB = {
    "id": "c" * 32,
    "kind": "ask",
    "argv": [],
    "status": "succeeded",
    "exit_code": 0,
    "command": f"immich-memories generate '--ask={SENTENCE}' --dry-run",
    "progress": {"label": "", "recent_asset_ids": []},
}
_REFUSED_PREVIEW = {
    "request": SENTENCE,
    "blocks": [
        {
            "head": "FILM",
            "lines": [
                "no film: not over yet (not possible yet: the period it asks for is not over)"
            ],
        }
    ],
    "pool": {"pictures": 14, "photos": 14, "videos": 0},
    "rules": None,
    "verdict": "not yet",
    "why": "14 pictures",
    "film": {"route": "none", "line": "no film", "outcome": "not over yet"},
    "preparation": None,
    "unfinished_period": {
        "label": f"{YEAR}-01-01 to {YEAR}-12-31",
        "ready_on": f"{YEAR + 1}-01-03",
    },
}


def _serve_the_refused_preview(page: Page, cuts: list[dict]) -> None:
    """The free-text reader is the model tier's; the fixture launch has none, so the API answers
    as `generate --ask --dry-run` does for a year still running, and the cut is only recorded."""
    job = {**_ASK_JOB, "started_at": time.time()}
    # WHY: the model tier is not part of the hermetic launch; these are its API answers.
    page.route(
        "**/api/v1/ask", lambda route: route.fulfill(json={"available": True, "tier": "full"})
    )
    page.route(
        "**/api/v1/ask/preview",
        lambda route: route.fulfill(status=202, json={**job, "status": "running"}),
    )
    page.route(
        f"**/api/v1/jobs/{job['id']}/events",
        lambda route: route.fulfill(
            body=f"data: {json.dumps(job)}\n\n", content_type="text/event-stream"
        ),
    )
    page.route(f"**/api/v1/jobs/{job['id']}", lambda route: route.fulfill(json=job))
    page.route(
        f"**/api/v1/ask/preview/{job['id']}", lambda route: route.fulfill(json=_REFUSED_PREVIEW)
    )

    def cut(route):
        cuts.append(route.request.post_data_json)
        route.fulfill(status=400, json={"detail": "The test stops the cut here."})

    # WHY: the cut of a sentence needs the model tier too; the test checks what the page sends.
    page.route("**/api/v1/cuts", cut)


@pytest.mark.feature("scope.unfinished-period")
def test_the_free_text_panel_makes_a_period_not_over_only_when_asked(page, launch_app_url):
    cuts: list[dict] = []
    _serve_the_refused_preview(page, cuts)
    page.goto(f"{launch_app_url}/app/create", wait_until="domcontentloaded", timeout=30_000)
    panel = page.locator("details").filter(has_text="Describe the film in your own words")
    panel.get_by_text("Describe the film in your own words").click()
    panel.get_by_label("Describe the film you want").fill(SENTENCE)
    panel.get_by_role("button", name="Preview", exact=True).click()

    note = _note(panel)
    expect(note).to_be_visible(timeout=30_000)
    box = note.get_by_label(MAKE_IT_ANYWAY)
    expect(box).not_to_be_checked()
    make = panel.get_by_role("button", name="Make the film")
    expect(make).to_have_count(0)
    # The badge agrees with the refusal: the pool fits, but the film is not possible yet.
    summary = panel.get_by_label("Preview", exact=True)
    expect(summary.get_by_text("Not yet", exact=True)).to_be_visible()
    expect(summary.get_by_text("Possible", exact=True)).to_have_count(0)
    _evidence(panel, "unfinished-period-ask")

    box.check()
    make.click()
    expect(panel.get_by_role("alert")).to_have_text("The test stops the cut here.")
    assert cuts == [
        {"ask": SENTENCE, "accounts": [], "allow_unfinished_period": True},
    ]
    # Used by that one film: unticked again, and no film without ticking it once more.
    expect(box).not_to_be_checked()
    expect(make).to_have_count(0)

    page.reload(wait_until="domcontentloaded")
    expect(_note(panel)).to_be_visible(timeout=30_000)
    expect(_note(panel).get_by_label(MAKE_IT_ANYWAY)).not_to_be_checked()
    expect(panel.get_by_role("button", name="Make the film")).to_have_count(0)
