"""Settings, Track files: add from the file picker, see what was refused, delete with a confirmation."""

from __future__ import annotations

import gzip
import shutil
import zipfile
from datetime import timedelta
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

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
