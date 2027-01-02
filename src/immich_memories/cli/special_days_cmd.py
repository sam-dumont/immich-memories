"""Discovering the days worth a memory of their own."""

from __future__ import annotations

import calendar
import json
import sys
from datetime import date, datetime
from pathlib import Path
from typing import TYPE_CHECKING

import click

from immich_memories.automation.catalogue import (
    entries_from,
    judged_by_this_build,
    load_catalogue,
    needs_a_reader,
    record_for,
    rows_outside,
    save_catalogue,
    without_rows_on,
)
from immich_memories.cli._helpers import console, print_error, print_line, print_success

if TYPE_CHECKING:
    from immich_memories.analysis.special_days.occasion import Born
    from immich_memories.automation.special_day_scan import DiscoveredDay
    from immich_memories.config import Config
    from immich_memories.db import Store
    from immich_memories.tracks.film import RecordedOutings


def register_special_day_commands(main: click.Group) -> None:
    """Register the special-days commands on the main CLI group."""
    _register_discover(main)
    _register_due(main)
    _register_transfer(main)


def _register_discover(main: click.Group) -> None:
    @main.command("discover-days")
    @click.option("--since", type=int, default=2007, help="First year to scan")
    @click.option(
        "--until",
        type=int,
        default=date.today().year,
        show_default="current year",
        help="Last year to scan",
    )
    @click.option(
        "--also-skip",
        multiple=True,
        metavar="HOLIDAY",
        help="Another holiday name or MM-DD to keep out, as the holidays are",
    )
    @click.option(
        "--rescan",
        is_flag=True,
        help="Start over, ignoring and replacing the existing catalogue",
    )
    @click.option(
        "--replace",
        is_flag=True,
        help="Re-scan --since..--until and replace every row those years already hold, "
        "dropping days that no longer qualify. Rows outside the period are kept, and so are "
        "the period's events when no text model can judge them again.",
    )
    def discover_days(
        since: int,
        until: int,
        also_skip: tuple[str, ...],
        rescan: bool,
        replace: bool,
    ) -> None:
        """Find days something happened on, and remember them for later.

        Meant to run occasionally rather than per generation: the point of a
        catalogue is a memory nobody asked for (five years to the day since
        the wedding), and that needs the days found in advance.

        Days inside a trip and holidays are skipped, since the trip and holiday
        memories already tell those stories. A day is kept only when the library
        knows what it was the occasion of: a close family birth or birthday from
        the people registry with that person on the day's pictures, an event
        the pictures show, or a standout recorded outing with pictures along
        the way. Only events from pictures need a text model.

        Resumes by default. With recordings, a year scanned before outings
        counted gets another look. --rescan starts over.

        --replace re-scans the years between --since and --until and replaces
        their catalogue rows with the newly qualifying days. It says how many rows it
        will replace before it starts, and it never touches a year outside the
        period. Without a text model it checks births, birthdays and outings
        again, keeps the period's other rows and says how many.

        The catalogue lives in the store; `days-export` writes it to a file.
        """
        found = _scan_library(since, until, also_skip, rescan=rescan, replace=replace)
        _write_catalogue(found, rescan=rescan or replace)
        print_success(f"{len(entries_from(found))} special days in the catalogue")


def _register_due(main: click.Group) -> None:
    @main.command("days-due")
    @click.option(
        "--on",
        type=click.DateTime(formats=["%Y-%m-%d"]),
        default=None,
        help="The date to look around (default today)",
    )
    def days_due(on: object) -> None:
        """Show which discovered days have an anniversary about now."""
        from immich_memories.automation.special_day_scan import anniversaries_due

        when = on.date() if on is not None else date.today()  # type: ignore[attr-defined]
        entries = entries_from(load_catalogue())

        for entry, years in anniversaries_due(entries, when):
            _print_anniversary(entry, years)
        stale = sum(1 for entry in entries if not judged_by_this_build(entry))
        print_success(f"{len(entries)} days in the catalogue, checked against {when}")
        if stale:
            print_line(
                f"[yellow]{stale} of them were judged by an older scan. "
                f"discover-days --replace --since YYYY --until YYYY re-asks a period.[/yellow]"
            )


def _register_transfer(main: click.Group) -> None:
    @main.command("days-export")
    @click.option(
        "--to",
        "target",
        type=click.Path(dir_okay=False, path_type=Path),
        default=None,
        help="Write to this file instead of standard output",
    )
    def days_export(target: Path | None) -> None:
        """Write the special-days catalogue as JSON, for a backup or a hand edit."""
        text = json.dumps(load_catalogue(), indent=1)
        if target is None:
            click.echo(text)
            return
        target.write_text(text + "\n")
        print_success(f"Catalogue written to {target}")

    @main.command("days-import")
    @click.option(
        "--from",
        "source",
        type=click.Path(exists=True, dir_okay=False, path_type=Path),
        required=True,
        help="A JSON catalogue, as days-export writes it",
    )
    def days_import(source: Path) -> None:
        """Replace the special-days catalogue with a JSON file's.

        Every record is kept as written, so an edited export comes back exactly. A file
        whose records do not read as a catalogue changes nothing.
        """
        try:
            records = json.loads(source.read_text())
            if not isinstance(records, list) or not all(isinstance(r, dict) for r in records):
                raise ValueError("a catalogue is a JSON list of objects")
            entries_from(records)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            print_error(f"{source} is not a catalogue: {exc}")
            sys.exit(1)
        save_catalogue(records)
        print_success(f"{len(records)} catalogue records imported from {source}")


def _length(start: datetime, end: datetime) -> str:
    minutes = round((end - start).total_seconds() / 60)
    hours, minutes = divmod(minutes, 60)
    if not hours:
        return f"{minutes}m"
    return f"{hours}h{minutes:02d}" if minutes else f"{hours}h"


def _print_anniversary(entry: DiscoveredDay, years: int) -> None:
    ago = "1 year ago" if years == 1 else f"{years} years ago"
    line = f"[bold]{ago}[/bold]  {entry.day}  {entry.title or entry.what}"
    if not judged_by_this_build(entry):
        line += "  [yellow]stale[/yellow]"
    # The window is what a film of this day is cut from, so the length beside it is the
    # window's; the day's active hours would contradict it.
    if entry.window:
        start, end = entry.window
        line += f"  [dim]{start:%H:%M}-{end:%H:%M}  {_length(start, end)}[/dim]"
    elif entry.active_hours:
        line += f"  [dim]{entry.active_hours}h[/dim]"
    console.print(line)
    if entry.event_id is not None:
        print_line(f"                --event-id {entry.event_id}")
    if entry.subtitle:
        console.print(f"                {entry.subtitle}")


def _years_in(catalogue: list[dict], *, version: str | None = None) -> set[int]:
    """Years the scan finished, so a resumed run does not repeat them.

    Recorded, not inferred from what was found. Reading finds as the record
    got it wrong in both directions: a year whose queries partly failed left
    one entry behind and was frozen half-scanned forever, and a year that was
    scanned cleanly and simply held nothing left no entry at all and was
    re-scanned in full on every resume.
    """
    return {
        entry["scanned"]
        for entry in catalogue
        if isinstance(entry.get("scanned"), int)
        and (version is None or entry.get("scan_version") == version)
    }


def _mark_year(found: list[dict], year: int, tracks: RecordedOutings | None) -> None:
    from immich_memories.automation.special_day_scan import SCAN_VERSION

    found[:] = [row for row in found if row.get("scanned") != year]
    marker: dict = {"scanned": year}
    if tracks is not None:
        marker["scan_version"] = SCAN_VERSION
    found.append(marker)


def _write_catalogue(found: list[dict], *, rescan: bool) -> None:
    """Write the catalogue, refusing to put nothing over something.

    `found` starts empty, and with the monthly errors that used to be
    swallowed an unreachable Immich wrote [] over twenty years of scanning
    and called it a success.
    """
    if not found and not rescan and load_catalogue():
        print_line(
            "[yellow]Found nothing; leaving the catalogue as it was. "
            "Pass --rescan to replace it.[/yellow]"
        )
        return
    save_catalogue(found)


def _homebase(config: object) -> tuple[float, float] | None:
    """Home coordinates, or None when this library has not set any.

    Trip exclusion is the scan's first filter and it needs a real home. A
    guessed one reads every day spent at the actual home as time away, and
    the year is swallowed before a single day is considered — so no home
    means no trip exclusion, not a stand-in for somebody else's.
    """
    return config.trips.home  # type: ignore[attr-defined]


def _carried_forward(
    since: int, until: int, *, rescan: bool, replace: bool, reads_events: bool = True
) -> list[dict]:
    """What survives this run, and a word to the operator about what does not.

    A replace with no text model to judge events (`reads_events` off) re-judges births and
    birthdays and recorded outings, so it keeps other rows of the period. One
    replace without a model once turned a year's 21 rows into 2.
    """
    if rescan:
        return []
    existing = load_catalogue()
    if not replace:
        return existing
    outside, _ = rows_outside(existing, since, until)
    kept, _ = rows_outside(existing, since, until, keep=None if reads_events else needs_a_reader)
    # Counted in days, as `days-due` and the closing line count them: the year markers and the
    # unjudged days are rows too, and counting rows made kept + found miss the total.
    days_outside = len(entries_from(outside))
    print_line(
        f"[yellow]--replace: re-scanning {since}-{until} and replacing the "
        f"{len(entries_from(existing)) - days_outside} special day(s) those years hold; "
        f"{days_outside} special day(s) outside the period are kept.[/yellow]"
    )
    if held := len(entries_from(kept)) - days_outside:
        print_line(
            f"[yellow]--replace with no text model: {held} event day(s) of {since}-{until} "
            "are kept as they were, since only a model can judge events again. A birth or a "
            "birthday the scan finds on one of their days replaces that row.[/yellow]"
        )
    return kept


def _scan_one_year(
    year: int,
    assets: list,
    found: list[dict],
    also_skip: tuple[str, ...],
    home: tuple[float, float] | None,
    config: Config,
    tracks: RecordedOutings | None = None,
) -> None:
    """Find one year's occasions, appending each to the catalogue."""
    from immich_memories.analysis.preparation.prepared_captions import prepared_captions
    from immich_memories.automation.special_day_scan import scan_year
    from immich_memories.cache.judgment_cache import judgment_bank
    from immich_memories.home_country import home_country
    from immich_memories.i18n import resolve_film_locale

    judgments = judgment_bank(config)
    # Revisiting a finished year for recordings must leave hand edits and known events intact.
    revisiting = year in _years_in(found)
    kept = {row.get("day") for row in found}
    reader = "rules" if revisiting else config.editorial.resolve_reader(config.llm.model)
    for day in scan_year(
        assets,
        llm_config=config.llm,
        home=home,
        extra_holidays=also_skip,
        country=home_country(config),
        analysis_config=config.analysis,
        trips_config=config.trips,
        captions=prepared_captions(config, tuple(asset.id for asset in assets)),
        judgments=judgments,
        still_seconds=config.photos.duration,
        reader=reader,
        per_year=config.automation.special_days_per_year,
        locale=resolve_film_locale(config.title_screens.locale),
        births=_close_family_births(),
        activities=_activities(assets, judgments, config) if reader == "model" else None,
        household_holidays=config.automation.extra_holidays,
        first_names=config.title_screens.use_first_name_only,
        tracks=tracks,
    ):
        # A recorded outing never displaces a hand-written or model-named event.
        if day.day.isoformat() in kept and (
            revisiting or (day.occasion and day.occasion.kind == "outing")
        ):
            continue
        found[:] = without_rows_on(found, day.day)
        found.append(record_for(day))
        if day.judged:
            console.print(f"  [green]{day.day}[/green]  {day.title or day.what}")
        else:
            because = day.unjudged_because or "nobody could say"
            console.print(f"  [dim]{day.day}  left unjudged: {because}[/dim]")

    # One write per year, the days with their marker. `scan_year` hands back the whole year
    # at once, so a write per day only rewrote the catalogue as many times as the year has
    # days. An interrupted year writes no marker, and is scanned again rather than standing as
    # half an answer; a day the reader could not be asked about is recorded unjudged.
    _mark_year(found, year, tracks)
    save_catalogue(found)


def _activities(assets: list, store: Store | None, config: Config) -> dict[str, str]:
    """What the activity head saw on each picture, as the store banked it; nothing without one."""
    from immich_memories.cache.embedding_cache import HeadFactStore

    version = config.editorial.active_head_versions.get("activity")
    if store is None or not version:
        return {}
    facts = HeadFactStore(store).facts_for(
        [asset.id for asset in assets], head="activity", version=version
    )
    return {asset_id: fact.label for asset_id, fact in facts.items()}


def _close_family_births() -> dict[date, tuple[Born, ...]]:
    """The days the owner's close family were born on, and who, from the people registry."""
    from immich_memories.analysis.special_days.occasion import close_family_births
    from immich_memories.people.context import load_people_prompt_context

    return close_family_births(load_people_prompt_context())


def _scan_library(
    since: int,
    until: int,
    also_skip: tuple[str, ...],
    *,
    rescan: bool = False,
    replace: bool = False,
) -> list[dict]:
    """Walk the years, asking about the days that stand out in each.

    Carries the existing catalogue forward so an interrupted scan resumes
    where it stopped rather than starting the twenty years again.
    """
    from immich_memories.analysis.corpus.name_filter import owned_by
    from immich_memories.api.sync_client import SyncImmichClient
    from immich_memories.automation.special_day_scan import SCAN_VERSION
    from immich_memories.config import get_config
    from immich_memories.tracks.film import RecordedOutings
    from immich_memories.tracks.library import ScanRunning, track_library

    config = get_config()
    home = _homebase(config)
    try:
        outings = RecordedOutings(track_library())
    except ScanRunning:
        raise click.ClickException(
            "A track scan is running. Run discover-days again when it finishes."
        ) from None
    if outings.waiting:
        raise click.ClickException(
            "Some track files are still waiting. Run tracks scan before discover-days."
        )
    found = _carried_forward(
        since,
        until,
        rescan=rescan,
        replace=replace,
        reads_events=config.editorial.resolve_reader(config.llm.model) == "model",
    )
    tracks = outings if outings.recorded else None
    already = _years_in(found, version=SCAN_VERSION if tracks else None)

    with SyncImmichClient(base_url=config.immich.url, api_key=config.immich.api_key) as client:
        # A partner's shared pictures are their days, not this library's (#2352).
        owner_id = client.get_current_user().id
        for year in range(since, until + 1):
            if year in already:
                console.print(f"[dim]{year}: already scanned[/dim]")
                continue
            assets = list(owned_by(owner_id, _year_of_assets(client, year)))
            if not assets:
                _mark_year(found, year, tracks)
                continue
            console.print(f"[dim]{year}: {len(assets)} assets[/dim]")
            _scan_one_year(year, assets, found, also_skip, home, config, tracks)
    return found


def _month_bounds(year: int, month: int) -> tuple[date, date]:
    """A month as [first day, last day], both ends included.

    The search API serializes a bare date upper bound as the END of that day,
    so this is a closed window and no day falls between two months. Naming the
    first of the next month instead swallows it whole: December returned New
    Year's Day, which was then catalogued under the following year and made
    resume skip scanning that year at all.

    calendar rather than hardcoded lengths, because February at 28 put the
    leap day in the gap between the February and March queries and made an
    event on one structurally undiscoverable.
    """
    return date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])


def _month_of_assets(client: object, year: int, month: int) -> list:
    """Every asset in one month, following the pages to the end.

    The densest months are the ones this command is looking for, and they are
    exactly the ones a single query truncates.
    """
    start, end = _month_bounds(year, month)
    found: list = []
    page = 1
    while True:
        res = client.search_metadata(  # type: ignore[attr-defined]
            taken_after=start,
            taken_before=end,
            page=page,
            size=1000,
        )
        found.extend(res.all_assets)
        if not res.next_page:
            return found
        page += 1


def _year_of_assets(client: object, year: int) -> list:
    """One year of assets, month by month, deduplicated.

    A month that fails is skipped rather than ending the scan, but a year in
    which every month failed is not an empty year — it is a broken
    connection, and reporting it as success wrote an empty catalogue over a
    good one.
    """
    by_id: dict[str, object] = {}
    failures = 0
    for month in range(1, 13):
        try:
            for asset in _month_of_assets(client, year, month):
                by_id[asset.id] = asset
        except Exception as exc:  # noqa: BLE001, PERF203 - one bad month is not the scan
            failures += 1
            console.print(f"[yellow]{year}-{month:02d}: {type(exc).__name__}[/yellow]")

    if failures == 12:
        msg = f"Every monthly query for {year} failed — is Immich reachable?"
        raise RuntimeError(msg)
    return list(by_id.values())
