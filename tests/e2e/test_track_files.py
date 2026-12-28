"""Settings, Track files: add from the file picker, see what was refused, delete with a confirmation."""

from __future__ import annotations

import gzip
import shutil
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from playwright.sync_api import Page, Route, expect

from tests.e2e.conftest import LaunchWorkspace
from tests.tracks.synthetic import START, fit, gpx, ride, tcx

pytestmark = pytest.mark.e2e


@pytest.mark.feature("tracks.keep")
def test_track_files_are_added_found_in_the_folder_and_deleted(
    page: Page, launch_app_url: str, launch_workspace: LaunchWorkspace, tmp_path: Path
) -> None:
    folder = launch_workspace.config_path.parent / "tracks"
    files = {
        "morning.fit": fit(ride(hours=1)),
        "same-morning.gpx": gpx(ride(hours=1)),
        "evening.tcx": tcx(ride(start=START + timedelta(hours=9), hours=2)),
        "holiday.txt.gpx": b"not a track",
    }
    for name, payload in files.items():
        (tmp_path / name).write_bytes(payload)
    page.goto(f"{launch_app_url}/app/settings", wait_until="domcontentloaded", timeout=30_000)
    section = page.get_by_role("region", name="Track files")
    expect(section).to_contain_text("No track files yet.", timeout=30_000)
    expect(section).to_contain_text(str(folder))

    section.locator('input[type="file"][multiple]').set_input_files(
        [tmp_path / name for name in files]
    )

    rows = section.get_by_test_id("track-list").get_by_role("listitem")
    expect(rows).to_have_count(2)
    status = section.locator('span[role="status"]')
    expect(status).to_have_text("Files added: 2 · Activities already there: 1 · Files skipped: 1")
    expect(section.get_by_role("alert")).to_have_text("holiday.txt.gpx: Not a GPX, TCX or FIT file")
    expect(rows.first).to_contain_text("40.0 km")

    (folder / "copied.gpx").write_bytes(gpx(ride(start=START + timedelta(days=1), hours=3)))
    section.get_by_role("button", name="Look for new files now").click()
    expect(rows).to_have_count(3, timeout=60_000)
    copied = rows.filter(has_text="copied.gpx")

    copied.get_by_role("button", name="Delete copied.gpx").click()
    copied.get_by_role("button", name="Cancel").click()
    assert (folder / "copied.gpx").exists()

    copied.get_by_role("button", name="Delete copied.gpx").click()
    copied.get_by_role("button", name="Delete", exact=True).click()

    expect(rows).to_have_count(2)
    expect(status).to_have_text("File deleted")
    assert not (folder / "copied.gpx").exists()


def test_a_long_history_shows_its_progress_and_a_summary_by_reason(
    page: Page, launch_app_url: str, tmp_path: Path
) -> None:
    files = []
    for number in range(60):
        path = tmp_path / f"{number}.fit"
        fixes = ride(start=START - timedelta(days=number), hours=0.5)
        # Every tenth was ridden on a home trainer.
        path.write_bytes(fit(fixes, detail=0 if number % 10 else 6))
        files.append(path)
    page.goto(f"{launch_app_url}/app/settings", wait_until="domcontentloaded", timeout=30_000)
    section = page.get_by_role("region", name="Track files")
    # The button's spinner is a status as well.
    status = section.locator('span[role="status"]')
    picker = section.locator('input[type="file"][multiple]')

    picker.set_input_files(files)
    expect(status).to_contain_text("of 60")
    expect(status).to_have_text("Files added: 54 · Files skipped: 6", timeout=60_000)
    reasons = section.get_by_role("alert")
    expect(reasons).to_contain_text("Indoor or virtual ride: its places are not real (6)")

    # Fifty to a page, and the button for the rest.
    rows = section.get_by_test_id("track-list").get_by_role("listitem")
    expect(rows).to_have_count(51)
    section.get_by_role("button", name="Show more").click()
    expect(section.get_by_role("button", name="Show more")).to_have_count(0)
    kept = rows.count()
    assert kept >= 54

    picker.set_input_files(files)
    expect(status).to_have_text("Activities already there: 54 · Files skipped: 6", timeout=60_000)
    expect(rows).to_have_count(kept)


def test_a_zip_and_a_folder_are_opened_on_the_way(
    page: Page, launch_app_url: str, tmp_path: Path
) -> None:
    def later(days: int) -> bytes:
        return fit(ride(start=START + timedelta(days=days), hours=1))

    export = tmp_path / "export.zip"
    with zipfile.ZipFile(export, "w", zipfile.ZIP_DEFLATED) as out:
        out.writestr("activities/one.fit.gz", gzip.compress(later(900)))
        out.writestr("../../two.fit", later(901))
        out.writestr("activities/huge.gpx", b" " * (26 * 1024**2))
        out.writestr("activities/cut.fit", later(902)[:-20])
        out.writestr("profile.csv", "name")
    not_a_zip = tmp_path / "broken.zip"
    not_a_zip.write_text("not a zip")
    folder = tmp_path / "history"
    (folder / "2024").mkdir(parents=True)
    (folder / "2024" / "three.fit").write_bytes(later(903))
    (folder / "holiday.jpg").write_text("not looked at")
    page.goto(f"{launch_app_url}/app/settings", wait_until="domcontentloaded", timeout=30_000)
    section = page.get_by_role("region", name="Track files")
    status = section.locator('span[role="status"]')
    refused = section.get_by_role("alert")

    section.get_by_label("Add track files").locator("visible=false").set_input_files(
        [export, not_a_zip]
    )
    expect(status).to_have_text("Files added: 2 · Files skipped: 3", timeout=30_000)
    expect(refused).to_contain_text("huge.gpx: Too large")
    expect(refused).to_contain_text("Damaged or incomplete (2)")

    section.get_by_label("Add a folder").locator("visible=false").set_input_files(folder)
    expect(status).to_have_text("Files added: 1", timeout=30_000)


@pytest.mark.feature("tracks.folders")
def test_a_mounted_folder_is_added_read_unplugged_and_taken_out(
    page: Page, launch_app_url: str, launch_workspace: LaunchWorkspace, tmp_path: Path
) -> None:
    own = launch_workspace.config_path.parent / "tracks"
    for number in range(2):
        payload = gpx(ride(start=START + timedelta(days=2000 + 400 * number), hours=1))
        (own / f"own-{number}.gpx").write_bytes(payload)
    mount = tmp_path / "mount"
    (mount / "2021").mkdir(parents=True)
    for number, sport in enumerate(("hiking", "cycling")):
        fixes = ride(start=START - timedelta(days=1100 - number), hours=1)
        (mount / "2021" / f"mounted-{sport}.gpx").write_bytes(gpx(fixes, sport=sport))
    page.goto(f"{launch_app_url}/app/settings", wait_until="domcontentloaded", timeout=30_000)
    section = page.get_by_role("region", name="Track files")
    folders = section.get_by_test_id("track-folders").get_by_role("listitem")
    named = folders.filter(has_text=str(mount))
    rows = section.get_by_test_id("track-list").get_by_role("listitem")
    wanted = section.get_by_label("Another folder on the server")

    wanted.fill("tracks")
    section.get_by_role("button", name="Use this folder").click()
    expect(section.get_by_role("alert")).to_contain_text("full path")
    expect(folders).to_have_count(1)

    wanted.fill(str(mount))
    section.get_by_role("button", name="Use this folder").click()
    expect(named).to_contain_text("Files: 2", timeout=60_000)
    expect(named).to_contain_text("Only read")

    section.get_by_label("Year").select_option("2021")
    expect(rows).to_have_count(2, timeout=60_000)
    section.get_by_label("Sport").select_option("hiking")
    expect(rows).to_have_count(1)
    expect(rows).to_contain_text("2021/mounted-hiking.gpx")
    expect(rows).to_contain_text("In a folder the app only reads")
    expect(rows.get_by_role("button")).to_have_count(0)

    shutil.rmtree(mount)
    mount.mkdir()
    section.get_by_role("button", name="Look for new files now").click()
    expect(named).to_contain_text("This folder is empty.", timeout=60_000)
    expect(named).to_contain_text("Files remembered but not used: 2")
    # Nothing is left of the chosen year, so the list goes back to every year.
    expect(section.get_by_label("Year")).to_have_value("")
    expect(rows.filter(has_text="own-0.gpx")).to_have_count(1)

    section.get_by_role("button", name=f"Remove {mount}").click()
    expect(folders).to_have_count(1, timeout=60_000)


def _a_year_on_show(page: Page, app_url: str, folder: Path, year: int, count: int) -> None:
    """The settings page, with `count` rides of a year nobody else rode in, and only those listed."""
    folder.mkdir(exist_ok=True)
    # A year can only be chosen when there are two.
    _ridden(folder, 1999, 0)
    for number in range(count):
        _ridden(folder, year, number)
    page.goto(f"{app_url}/app/settings", wait_until="domcontentloaded", timeout=30_000)
    section = page.get_by_role("region", name="Track files")
    section.get_by_role("button", name="Look for new files now").click()
    expect(section.get_by_label("Year").get_by_role("option", name=str(year))).to_have_count(
        1, timeout=60_000
    )
    section.get_by_label("Year").select_option(str(year))
    expect(section).to_contain_text(f"Files: {count}", timeout=60_000)


def _ridden(folder: Path, year: int, number: int) -> Path:
    path = folder / f"{year}-{number}.fit"
    start = datetime(year, 1, 1, 8, tzinfo=UTC) + timedelta(days=number)
    path.write_bytes(fit(ride(start=start, hours=0.5)))
    return path


def test_show_more_counts_while_an_upload_still_refreshes_the_list(
    page: Page, launch_app_url: str, launch_workspace: LaunchWorkspace, tmp_path: Path
) -> None:
    folder = launch_workspace.config_path.parent / "tracks"
    _a_year_on_show(page, launch_app_url, folder, 2011, 60)
    section = page.get_by_role("region", name="Track files")
    rows = section.get_by_test_id("track-list").get_by_role("listitem")
    expect(rows).to_have_count(51)
    held: list[Route] = []

    def wait_for_requests(count: int) -> None:
        for _ in range(100):
            if len(held) >= count:
                return
            page.wait_for_timeout(50)
        raise AssertionError(f"{len(held)} list requests came, not {count}")

    # The refresh and the click wait here; whatever is asked after them goes through.
    page.route(
        "**/api/v1/tracks?*",
        lambda route: held.append(route) if len(held) < 2 else route.continue_(),
    )
    section.locator('input[type="file"][multiple]').set_input_files(_ridden(tmp_path, 2011, 60))
    wait_for_requests(1)
    section.get_by_role("button", name="Show more").click()
    wait_for_requests(2)
    # The refresh answers first, then the click.
    refresh, more = held
    with page.expect_event("requestfinished", lambda request: request == refresh.request):
        refresh.continue_()
    more.continue_()

    expect(rows).to_have_count(61)
    expect(section.get_by_role("button", name="Show more")).to_have_count(0)


def test_a_refresh_keeps_every_row_on_show_past_one_request(
    page: Page, launch_app_url: str, launch_workspace: LaunchWorkspace
) -> None:
    folder = launch_workspace.config_path.parent / "tracks"
    _a_year_on_show(page, launch_app_url, folder, 2012, 230)
    section = page.get_by_role("region", name="Track files")
    rows = section.get_by_test_id("track-list").get_by_role("listitem")
    for shown in (51, 101, 151, 201):
        expect(rows).to_have_count(shown)
        section.get_by_role("button", name="Show more").click()
    expect(rows).to_have_count(230)

    _ridden(folder, 2012, 230)
    section.get_by_role("button", name="Look for new files now").click()

    expect(section).to_contain_text("Files: 231", timeout=60_000)
    expect(rows).to_have_count(231)
