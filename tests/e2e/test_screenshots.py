"""Capture the web client for the docs, in light and dark.

Every frame comes from the hermetic launch -- the fake Immich service and the scripted
editorial route -- so nothing personal can reach a screenshot. Each theme is one pass through
the flow: the brief, the cut in progress, the review, an edit, the render, the pool, and the
pages around them. The files land in docs-site/static/img/screenshots/ under the names the docs
embed (a `dark-` prefix for the dark theme).

Usage:
    make screenshots          # light + dark, saves to docs-site/
"""

from __future__ import annotations

import base64
import json
import re
import subprocess
from collections.abc import Generator
from pathlib import Path
from urllib.parse import urljoin

import pytest
import yaml
from playwright.sync_api import Page, expect
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from immich_memories.people.transfer import import_document
from tests.e2e.conftest import _launch_workspace, _serve_launch, set_theme
from tests.e2e.fake_editorial import active_cut, active_minutes
from tests.e2e.fake_library import LIBRARY, MONTH, TRIP, YEAR
from tests.e2e.family_tree_household import household
from tests.e2e.redaction import redact_page
from tests.e2e.test_job_errors import _running_job
from tests.e2e.test_unfinished_period import (  # noqa: F401 -- the fixture is used by name
    _monthly_brief,
    _note,
    mid_fixture_month,
)
from tests.e2e.web_flow import contact_sheet, cut_month, render, the_film

pytestmark = [pytest.mark.e2e, pytest.mark.visual]

_THEMES = ("light", "dark")
# Tall enough for the whole brief down to Cut, and the render panel down to Render.
_VIEWPORT = {"width": 1440, "height": 1000}


@pytest.fixture(scope="session")
def browser_type_launch_args(browser_type_launch_args: dict) -> dict:
    # WHY: Linux Chromium hints glyphs to the pixel grid, which spreads Inter's letters; the docs
    # show the client the way a desktop browser draws it, whatever machine captured it.
    args = [*browser_type_launch_args.get("args", []), "--font-render-hinting=none"]
    return {**browser_type_launch_args, "args": args}


# Children in swimsuits running through a fountain, as a nudity detector that misread it
# would bank it: the false positive the owner clears by hand. Seeded by the recipe, never
# placed by hand; early in the month, so its tile is on the pool's first page.
_HELD = "home-0704-fountain"


def _name(base: str, theme: str) -> str:
    return f"dark-{base}" if theme == "dark" else base


def _settle(page: Page) -> None:
    """Park the pointer, wait for every visible picture, redact temp paths."""
    page.mouse.move(0, 0)
    # A default install has no Demo mode switch (`server.enable_demo_mode`); neither do the docs.
    page.evaluate(
        "document.querySelectorAll('[aria-label=\"Demo mode\"]').forEach(b => b.style.display = 'none')"
    )
    # Public docs describe the UI, not this checkout's inferred version or commit hash.
    page.get_by_test_id("build-version").evaluate_all(
        "elements => elements.forEach(el => el.style.visibility = 'hidden')"
    )
    page.wait_for_function(
        # Only what the frame shows: a lazy thumbnail below the fold is never fetched.
        "() => [...document.images].filter(i => { const r = i.getBoundingClientRect();"
        " return r.height > 0 && r.bottom > 0 && r.top < innerHeight"
        " && getComputedStyle(i).visibility !== 'hidden'; }).every(i => i.complete)",
        timeout=30_000,
    )
    # WHY: the hermetic launch writes under a pytest temp root that carries the developer's
    # user name in its path; the redaction rewrites those lines and refuses a leaked address.
    redact_page(page)
    page.wait_for_timeout(300)


def _save(page: Page, directory: Path, name: str, *, full: bool = False) -> None:
    _settle(page)
    page.screenshot(path=str(directory / f"{name}.png"), full_page=full)


def _save_part(page: Page, locator, directory: Path, name: str) -> None:
    locator.scroll_into_view_if_needed()
    _settle(page)
    locator.screenshot(path=str(directory / f"{name}.png"))


def _save_padded(page: Page, locator, directory: Path, name: str, pad: int = 24) -> None:
    """A part of the page with room around it, so its borders are not cut at the frame's edge."""
    _to_top(locator, 96)
    _settle(page)
    box = locator.bounding_box()
    assert box is not None
    page.screenshot(
        path=str(directory / f"{name}.png"),
        clip={
            "x": box["x"] - pad,
            "y": box["y"] - pad,
            "width": box["width"] + 2 * pad,
            "height": box["height"] + 2 * pad,
        },
    )


def _to_top(locator, margin: int = 24) -> None:
    """Scroll `locator` to the top of whatever scrolls it: the app scrolls its main column,
    not the window, so `window.scrollTo` moves nothing."""
    locator.evaluate(
        "(el, m) => { el.style.scrollMarginTop = m + 'px'; el.scrollIntoView({block: 'start'}); }",
        margin,
    )


def _blur(page: Page) -> None:
    page.evaluate("document.activeElement && document.activeElement.blur()")


# The job panel follows the cut through server-sent events, and every event swaps the row of
# pictures just read, so during a counted stage that row is always half loaded. `__holdJobs`
# lets the capture hold the panel still for a moment; EventSource reconnects on release and the
# server sends the job as it is by then, so nothing the page needs is lost.
_HOLDABLE_JOBS = """
window.__holdJobs = false;
const Base = window.EventSource;
window.EventSource = class extends Base {
  set onmessage(handler) {
    super.onmessage = (event) => { if (!window.__holdJobs) handler(event); };
  }
  get onmessage() { return super.onmessage; }
};
"""


def _hold_a_counted_stage(page: Page) -> None:
    """Hold the job panel on a counted stage whose row of pictures has fully loaded."""
    counted = (
        "() => { const panel = document.querySelector('[aria-label=\"Progress\"]');"
        " const imgs = document.querySelectorAll('[aria-label=\"Pictures just read\"] img');"
        " return panel && /\\d+ of \\d+/.test(panel.textContent) && imgs.length >= 6; }"
    )
    loaded = (
        "() => [...document.querySelectorAll('[aria-label=\"Pictures just read\"] img')]"
        ".every(i => i.complete)"
    )
    for _ in range(20):
        page.wait_for_function(counted, polling=50, timeout=120_000)
        page.evaluate("window.__holdJobs = true")
        try:
            page.wait_for_function(loaded, timeout=5_000)
        except PlaywrightTimeoutError:
            page.evaluate("window.__holdJobs = false")
            continue
        return
    raise AssertionError("no counted stage held still long enough to load its pictures")


def _open(page: Page, url: str, theme: str) -> None:
    page.add_init_script(_HOLDABLE_JOBS)
    page.set_viewport_size(_VIEWPORT)
    page.goto(url, wait_until="domcontentloaded", timeout=30_000)
    set_theme(page, theme)


def _brief_for_the_month(page: Page) -> None:
    page.get_by_text("Monthly Highlights", exact=True).click()
    page.get_by_label("Year", exact=True).fill(str(YEAR))
    page.get_by_label("Month", exact=True).select_option(str(MONTH))


@pytest.mark.parametrize("theme", _THEMES)
def test_capture_memory_walkthrough(
    page: Page, launch_app_url: str, screenshot_dir: Path, theme: str
) -> None:
    """The brief, the cut, the review, an edit, the render: every frame the docs embed."""
    d = screenshot_dir
    _open(page, f"{launch_app_url}/app/create", theme)
    _brief_for_the_month(page)
    # The brief as a first visit sees it: the type, the month, the command and Cut, no panel open.
    _blur(page)
    _save(page, d, _name("memory-brief", theme))
    page.get_by_text("Length and pictures").click()
    # The length the recorded run was cut at, so the review shows no "selected less" notice; the
    # scripted month holds 79 s of pictures and video, which 1.5 minutes fits with its titles.
    page.get_by_label("Length in minutes", exact=False).fill(str(active_minutes() or 1.5))
    page.get_by_label("Who may see it").select_option("just-us")
    _blur(page)
    # The panel alone: the page around it is the brief the shot above already shows.
    length = page.locator("details").filter(has_text="Length and pictures")
    _save_padded(page, length, d, _name("memory-brief-sharing", theme))
    page.get_by_label("Who may see it").select_option("")

    page.get_by_role("button", name="Cut", exact=True).click()
    progress = page.get_by_role("region", name="Progress")
    expect(progress).to_be_visible(timeout=60_000)
    _hold_a_counted_stage(page)
    _save_padded(page, progress, d, _name("first-film-progress", theme))
    page.evaluate("window.__holdJobs = false")

    page.wait_for_url("**/app/runs/**", timeout=240_000)
    thesis, kept = active_cut()
    # A run with the default titles writes no summary, and the page then shows none.
    if thesis:
        expect(page.get_by_text(thesis)).to_be_visible()
    expect(contact_sheet(page)).to_have_count(len(kept))
    _save(page, d, _name("memory-story", theme))
    page.get_by_role("radio", name="Stories").click()
    _save(page, d, _name("memory-story-ranked", theme))
    page.get_by_role("radio", name="Contact sheet").click()

    # An edit: one picture out, one swapped for another of its moment, then kept as a revision.
    inspector = page.get_by_role("article", name="Picture review")
    contact_sheet(page).nth(1).click()
    inspector.get_by_role("button", name="Remove from this cut").click()
    swappable = next((i for i in range(len(kept)) if i != 1 and _has_alternatives(page, i)), None)
    if swappable is not None:
        inspector.get_by_role("list", name="Other pictures of this moment").get_by_role(
            "button"
        ).first.click()
        inspector.get_by_role("button", name="Use this picture instead").click()
    # Both edits sit in the first row: show that row, the inspector beside it and the change bar.
    _to_top(page.get_by_role("list", name="Cut contact sheet"), 64)
    _save(page, d, _name("memory-review-edit", theme))
    # Close the comparison so the focused capture ends after the replacement strip.
    inspector.get_by_role("list", name="Other pictures of this moment").locator(
        'button[aria-pressed="true"]'
    ).click()
    # Capture the editing controls with room around the complete replacement strip.
    # The full inspector is taller than the viewport and its sticky change bar obscures it.
    # Give the inspector enough vertical room that the sticky revision bar cannot cover it.
    capture_viewport = page.viewport_size
    assert capture_viewport is not None
    page.set_viewport_size({**capture_viewport, "height": 1600})
    _to_top(inspector, 64)
    # Add breathing room after this section, without altering its controls or content.
    alternatives_section = inspector.get_by_role(
        "list", name="Other pictures of this moment"
    ).locator("xpath=..")
    alternatives_section.evaluate("el => el.style.paddingBottom = '24px'")
    _settle(page)
    box = inspector.bounding_box()
    alternatives = alternatives_section.bounding_box()
    assert box is not None and alternatives is not None
    page.screenshot(
        path=str(d / f"{_name('first-film-edit', theme)}.png"),
        clip={
            "x": box["x"] - 24,
            "y": box["y"] - 24,
            "width": box["width"] + 48,
            "height": alternatives["y"] + alternatives["height"] - box["y"] + 24,
        },
    )
    alternatives_section.evaluate("el => el.style.paddingBottom = ''")
    page.set_viewport_size(capture_viewport)
    page.get_by_role("button", name="Save revision").click()
    expect(page.get_by_role("status").filter(has_text="Saved as revision")).to_be_visible()

    panel = page.get_by_role("region", name="Render")
    panel.get_by_label("What to render").select_option(label="Revision 1")
    render(page, resolution="720p")
    expect(the_film(page)).to_be_visible(timeout=600_000)
    _show_the_film_at(page, 10.0, d)
    _to_top(panel)
    _save(page, d, _name("memory-export", theme))


def _show_the_film_at(page: Page, seconds: float, scratch: Path) -> None:
    """Put a frame of the rendered film in the page's player, the birthday cake the demo
    shows too.

    WHY: Playwright's Chromium ships without an H.264 decoder, so the player reads the film's
    length and never draws a frame: a blank box, or a spinner. The frame comes from the very file
    the page is playing, cut out with FFmpeg and set as the player's poster.
    """
    film = the_film(page)
    source = film.evaluate("v => v.currentSrc || v.src")
    body = page.request.get(urljoin(page.url, source)).body()
    movie, still = scratch / ".film.mp4", scratch / ".film.jpg"
    movie.write_bytes(body)
    try:
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-y",
                "-ss",
                str(seconds),
                "-i",
                str(movie),
                "-frames:v",
                "1",
                "-q:v",
                "2",
                str(still),
            ],
            check=True,
        )
        poster = "data:image/jpeg;base64," + base64.b64encode(still.read_bytes()).decode()
    finally:
        movie.unlink(missing_ok=True)
        still.unlink(missing_ok=True)
    # Without a decoder the controls read 0:00 and greyed out, which looks broken; the frame alone
    # reads as the film.
    film.evaluate("(v, url) => { v.pause(); v.poster = url; v.controls = false; }", poster)


def _has_alternatives(page: Page, index: int) -> bool:
    contact_sheet(page).nth(index).click()
    return (
        page.get_by_role("article", name="Picture review")
        .get_by_role("list", name="Other pictures of this moment")
        .count()
        > 0
    )


@pytest.mark.parametrize("theme", _THEMES)
def test_capture_a_period_that_is_not_over(
    page: Page,
    launch_app_url: str,
    mid_fixture_month: None,  # noqa: F811
    screenshot_dir: Path,
    theme: str,
) -> None:
    """The refusal of a month still running, with Make it anyway unticked under it."""
    _open(page, f"{launch_app_url}/app/create", theme)
    _monthly_brief(page, launch_app_url)
    page.get_by_role("button", name="Cut", exact=True).click()
    expect(_note(page)).to_be_visible(timeout=120_000)
    progress = page.get_by_role("region", name="Progress")
    expect(progress.get_by_role("alert")).to_contain_text("is not over yet")
    # The refusal is the job panel's, the tick is the note's right under it: one picture holds both.
    _to_top(progress, 96)
    _settle(page)
    top, bottom = progress.bounding_box(), _note(page).bounding_box()
    assert top is not None and bottom is not None
    page.screenshot(
        path=str(screenshot_dir / f"{_name('unfinished-period', theme)}.png"),
        clip={
            "x": top["x"] - 8,
            "y": top["y"] - 6,
            "width": top["width"] + 16,
            "height": bottom["y"] + bottom["height"] - top["y"] + 12,
        },
    )


@pytest.mark.parametrize("theme", _THEMES)
def test_capture_an_empty_cut(
    page: Page, launch_app_url: str, screenshot_dir: Path, theme: str
) -> None:
    """A cut whose every picture was dropped: the count of each reason and the button that
    turns the fix on."""
    job = {**_running_job(), "id": "c" * 32}
    failed = {
        **job,
        "status": "failed",
        "exit_code": 1,
        "empty_cut": {
            "found": 24,
            "dropped": [{"kind": "provenance", "count": 20}, {"kind": "date", "count": 4}],
            "fix": "accept_any_provenance",
        },
    }
    # WHY: the scripted editor always keeps its cut, so the API boundary supplies the answer a
    # library of copies without camera metadata gets (`test_job_errors` checks the same one).
    page.route("**/api/v1/jobs/active", lambda route: route.fulfill(json=job))
    page.route(
        f"**/api/v1/jobs/{job['id']}/events",
        lambda route: route.fulfill(
            body=f"data: {json.dumps(failed)}\n\n", content_type="text/event-stream"
        ),
    )
    page.route(
        f"**/api/v1/jobs/{job['id']}/output", lambda route: route.fulfill(json={"output": ""})
    )
    _open(page, f"{launch_app_url}/app/create", theme)
    note = page.get_by_role("region", name="Why the cut is empty")
    expect(note.get_by_role("button", name="Turn it on")).to_be_visible(timeout=30_000)
    _save_padded(page, note, screenshot_dir, _name("empty-cut", theme), pad=6)


@pytest.mark.parametrize("theme", _THEMES)
def test_capture_trip_brief(
    page: Page, launch_app_url: str, screenshot_dir: Path, theme: str
) -> None:
    _open(page, f"{launch_app_url}/app/create", theme)
    page.get_by_text("Trip", exact=True).click()
    page.get_by_label("Year", exact=True).fill(str(YEAR))
    trips = page.get_by_role("list", name="Trips").get_by_role("listitem")
    trips.filter(has_text=TRIP[0].day).click(timeout=60_000)
    _save(page, screenshot_dir, _name("memory-trip-brief", theme))


@pytest.mark.parametrize("theme", _THEMES)
def test_capture_the_pool_and_picture_decisions(
    page: Page, launch_app_url: str, launch_workspace, screenshot_dir: Path, theme: str
) -> None:
    """The pool's outcomes, a held picture and its clear dialog, Never use (#1324), and the
    ticks previewed as a revision of the same cut."""
    from immich_memories.store import owner_decisions
    from tests.e2e.test_picture_decisions import flag_by_the_detector, store_of

    store = store_of(launch_workspace)
    flag_by_the_detector(store, _HELD)
    _thesis, kept = active_cut()
    ticked = next(p.asset_id for p in LIBRARY if p.asset_id not in kept and p.asset_id != _HELD)
    d = screenshot_dir
    try:
        _open(page, f"{launch_app_url}/app/create", theme)
        cut_month(page, launch_app_url, minutes=active_minutes() or 1.5)
        page.get_by_role("link", name="Pool", exact=True).click()
        tiles = page.get_by_role("list", name="Pool").get_by_role("listitem")
        expect(tiles.first).to_be_visible(timeout=30_000)
        _save(page, d, _name("memory-pool-outcomes", theme))

        order = [picture.asset_id for picture in LIBRARY]
        held = tiles.nth(order.index(_HELD))
        expect(held.get_by_text(re.compile("^Held: "))).to_be_visible()
        _save_part(page, held, d, _name("pictures-pool-held", theme))
        held.get_by_role("button", name="Clear hold").click()
        dialog = page.get_by_role("dialog")
        expect(dialog).to_be_visible()
        page.wait_for_timeout(400)
        _save_part(page, dialog, d, _name("pictures-clear-dialog", theme))
        dialog.get_by_role("button", name="Clear hold").click()
        expect(held.get_by_text(re.compile("^You cleared its hold"))).to_be_visible()

        other = tiles.nth(order.index(ticked))
        other.get_by_role("button", name="Never use").click()
        expect(
            other.get_by_text("Marked Never use. Tick it to include it in this revision.")
        ).to_be_visible()
        _save_part(page, other, d, _name("pictures-pool-never-use", theme))

        # The owner's last pass: tick the held picture in and preview it, nothing chosen again.
        held.get_by_role("checkbox", name="In the film").check()
        expect(page.get_by_text(re.compile(r"^Add: 1"))).to_be_visible()
        page.get_by_role("button", name="Preview with these choices").click()
        added = contact_sheet(page).get_by_text("Added", exact=True)
        expect(added).to_have_count(1, timeout=30_000)
    finally:
        for asset_id in (_HELD, ticked):
            owner_decisions.forget(store, asset_id)


@pytest.mark.parametrize("theme", _THEMES)
def test_capture_the_pages_around_the_film(
    page: Page, launch_app_url: str, screenshot_dir: Path, theme: str
) -> None:
    """One run's details, suggestions and settings, as a first visit sees them."""
    d = screenshot_dir
    _open(page, f"{launch_app_url}/app/runs", theme)
    cards = page.get_by_role("list", name="Runs").get_by_role("listitem")
    expect(cards.first).to_be_visible(timeout=30_000)
    # The details worth showing belong to a film: its output path, delivery and phase timings.
    # The newest card can be a cut or a preview, so open cards until one was rendered.
    links = [
        cards.nth(i).get_by_role("link").first.get_attribute("href") for i in range(cards.count())
    ]
    details = page.get_by_role("heading", name="Run details")
    for href in links:
        page.goto(urljoin(launch_app_url, href or ""))
        expect(details).to_be_visible(timeout=30_000)
        if page.get_by_text(re.compile(r"^Saved to: ")).count():
            break
    _save_padded(page, details.locator("xpath=.."), d, _name("run-details", theme))

    page.goto(f"{launch_app_url}/app/suggestions")
    expect(page.get_by_role("heading", level=1)).to_be_visible()
    page.wait_for_load_state("networkidle")
    _save(page, d, _name("suggestions", theme))

    page.goto(f"{launch_app_url}/app/settings")
    expect(page.get_by_role("heading", name="Immich Connection")).to_be_visible()
    page.wait_for_load_state("networkidle")
    _save(page, d, _name("settings-config", theme))


# What the owner confirms on the People page; the family tree suggests the rest on Kit's card:
# Pat as a grandparent, through Robin, and Charlie as the other parent, as Robin's partner.
_CONFIRMED = (
    ("Robin", "parent-of", "Kit"),
    ("Pat", "parent-of", "Robin"),
    ("Charlie", "partner-of", "Robin"),
)


@pytest.mark.parametrize("theme", _THEMES)
def test_capture_relationship_suggestions(
    page: Page, launch_app_url: str, roster_restored: None, screenshot_dir: Path, theme: str
) -> None:
    """A card whose confirmed links imply others: the suggestions, their chains, Accept all."""
    _open(page, f"{launch_app_url}/app/settings/people", theme)
    page.wait_for_load_state("networkidle")
    if page.get_by_text("Nobody yet.", exact=False).count():
        page.get_by_role("button", name="Rescan the library").click()
    card = page.get_by_role("listitem").filter(has=page.locator("p.font-semibold", has_text="Kit"))
    expect(card).to_be_visible(timeout=120_000)
    page.evaluate(
        """async (confirmed) => {
          const roster = await (await fetch('/api/v1/roster')).json();
          const id = (name) => roster.people.find((p) => p.name === name).person_id;
          for (const [who, kind, whom] of confirmed) {
            const response = await fetch(`/api/v1/roster/${encodeURIComponent(id(who))}/relationships`, {
              method: 'POST',
              headers: {'content-type': 'application/json'},
              body: JSON.stringify({kind, target_id: id(whom)}),
            });
            if (!response.ok) throw new Error(`${who} ${kind} ${whom}: ${response.status}`);
          }
        }""",
        [list(row) for row in _CONFIRMED],
    )
    page.reload()
    suggested = card.locator("[data-testid='relationship-row'][data-status='suggested']")
    expect(suggested.first).to_be_visible(timeout=30_000)
    page.wait_for_load_state("networkidle")
    _save_padded(page, card, screenshot_dir, _name("people-relationship-suggestions", theme), pad=8)


@pytest.mark.parametrize("theme", _THEMES)
def test_capture_the_family_tree(
    page: Page,
    launch_app_url: str,
    launch_workspace,
    roster_restored: None,
    screenshot_dir: Path,
    theme: str,
) -> None:
    """The fixture household's tree: couples, children, a sibling group and one suggestion."""
    import_document(launch_workspace.store(), household(), replace=True)
    _open(page, f"{launch_app_url}/app/settings/people", theme)
    tree = page.get_by_role("region", name="Family tree")
    tree.get_by_role("button", name="Draw the family tree").click()
    expect(tree.get_by_test_id("tree-person")).to_have_count(9, timeout=30_000)
    page.wait_for_load_state("networkidle")
    _save_padded(page, tree, screenshot_dir, _name("people-family-tree", theme), pad=8)


@pytest.fixture(scope="session")
def first_launch_workspace(first_launch_workspace):
    """Use the shipped Basic tier, independent of the capture host's GPU."""
    config = yaml.safe_load(first_launch_workspace.config_path.read_text())
    config["tier"] = "basic"
    first_launch_workspace.config_path.write_text(yaml.safe_dump(config))
    return first_launch_workspace


@pytest.mark.parametrize("theme", _THEMES)
def test_capture_first_run_model_setup(
    page: Page, first_launch_app_url: str, screenshot_dir: Path, tmp_path: Path, theme: str
) -> None:
    """The first-install consent card, readable at a phone's documentation width."""
    _open(page, f"{first_launch_app_url}/app/create", theme)
    card = page.get_by_role("region", name="Download models", exact=True)
    expect(card.get_by_role("button", name="Download models", exact=True)).to_be_enabled()
    # Keep a desktop capture in test artifacts for review, without publishing its empty margins.
    _save(page, tmp_path, _name("model-setup-desktop", theme))
    page.set_viewport_size({"width": 390, "height": 844})
    _to_top(card, 96)
    _save_part(page, card, screenshot_dir, _name("model-setup", theme))


@pytest.mark.parametrize("theme", _THEMES)
def test_capture_the_sign_in_page(
    page: Page,
    tmp_path_factory,
    fake_immich_server,
    screenshot_dir: Path,
    theme: str,
) -> None:
    """The sign-in page a `basic` install opens on."""
    from tests.e2e.conftest import _build_launch_environment
    from tests.e2e.web_flow import served_ui

    root = tmp_path_factory.mktemp("sign-in")
    env = _build_launch_environment(root)
    env |= {
        "IMMICH_URL": fake_immich_server.base_url,
        "IMMICH_API_KEY": fake_immich_server.api_key,
        "IMMICH_MEMORIES_AUTH__ENABLED": "true",
        "IMMICH_MEMORIES_AUTH__PROVIDER": "basic",
        "IMMICH_MEMORIES_AUTH__USERNAME": "owner",
        "IMMICH_MEMORIES_AUTH__PASSWORD": "screenshot-only",  # noqa: S105 - a throwaway fixture
    }
    with served_ui(env, root / "server.log") as url:
        page.set_viewport_size(_VIEWPORT)
        page.goto(f"{url}/app/login")
        set_theme(page, theme)
        expect(page.get_by_role("button", name="Sign in")).to_be_visible()
        _save(page, screenshot_dir, _name("login", theme))


@pytest.fixture(scope="module")
def accounts_app_url(tmp_path_factory, fake_immich_server) -> Generator[str, None, None]:
    """The hermetic launch with a second account, `partner`, which the fake service also answers."""
    workspace = _launch_workspace(tmp_path_factory.mktemp("accounts-shots"), fake_immich_server)
    config = yaml.safe_load(workspace.config_path.read_text())
    config["immich"]["accounts"] = {
        "partner": {
            "url": fake_immich_server.base_url,
            "api_key": fake_immich_server.partner_api_key,
        }
    }
    workspace.config_path.write_text(yaml.safe_dump(config))
    yield from _serve_launch(workspace, models_fetched=True)


@pytest.mark.parametrize("theme", _THEMES)
def test_capture_a_second_account(
    page: Page, accounts_app_url: str, screenshot_dir: Path, theme: str
) -> None:
    """A person linked across two accounts, a saved group, and both on the New memory page."""
    d = screenshot_dir
    _open(page, f"{accounts_app_url}/app/settings/people", theme)
    page.wait_for_load_state("networkidle")
    if page.get_by_text("Nobody yet.", exact=False).count():
        page.get_by_role("button", name="Rescan the library").click()
    # Every card's relationship picker names Robin too; the card's own title is its first line.
    card = page.get_by_role("listitem").filter(
        has=page.locator("p.font-semibold", has_text="Robin")
    )
    expect(card).to_be_visible(timeout=120_000)
    bound = card.get_by_test_id("account-link").get_by_role("link", name="Open in Immich")
    # The first theme's pass links and saves; the second finds both already there. The partner
    # account holds a Robin of its own, so it is the first thing offered.
    if not bound.count():
        card.get_by_text("Link a person from partner").click()
        card.get_by_test_id("link-suggestion").get_by_role(
            "button", name="Link", exact=True
        ).click()
    expect(bound).to_be_visible(timeout=15_000)
    groups = page.get_by_role("region", name="Saved groups")
    if not groups.get_by_text("Parents", exact=True).count():
        groups.get_by_label("Label", exact=True).fill("Parents")
        groups.get_by_label("Pick the people", exact=True).select_option(label=["Robin", "Charlie"])
        groups.get_by_role("button", name="Save group", exact=True).click()
    expect(groups.get_by_text("Parents", exact=True)).to_be_visible(timeout=15_000)
    # Opened again, so the link picker is closed, as someone returning to the page sees it.
    page.reload()
    expect(bound).to_be_visible(timeout=30_000)
    page.wait_for_load_state("networkidle")
    # The cards sit 16 px apart; a narrower margin keeps the neighbours out of the frame.
    _save_padded(page, card, d, _name("people-accounts-bind", theme), pad=8)
    _save_padded(page, groups, d, _name("people-saved-groups", theme))

    page.goto(f"{accounts_app_url}/app/create", wait_until="domcontentloaded")
    page.get_by_text("Multi-Person", exact=True).click()
    page.get_by_label("Year", exact=True).fill("2024")
    parents = page.get_by_role("button", name=re.compile(r"^Parents"))
    with page.expect_response(lambda r: r.url.endswith("/api/v1/cuts/command")):
        parents.click()
    for account in ("primary", "partner"):
        with page.expect_response(lambda r: r.url.endswith("/api/v1/cuts/command")):
            page.get_by_text(account, exact=True).click()
    command = page.locator("code[aria-label='Command']")
    expect(command).to_contain_text("--accounts=primary,partner")
    _blur(page)
    # From the people to the command they turn into, the two collapsed panels between them.
    people = page.get_by_role("group", name="People")
    _to_top(people, 96)
    _settle(page)
    top, bottom = people.bounding_box(), command.bounding_box()
    assert top is not None and bottom is not None
    page.screenshot(
        path=str(d / f"{_name('memory-brief-accounts', theme)}.png"),
        clip={
            "x": top["x"] - 24,
            "y": top["y"] - 24,
            "width": top["width"] + 48,
            # Only 6 px under the command: the Cut button starts 8 px below it.
            "height": bottom["y"] + bottom["height"] - top["y"] + 30,
        },
    )
