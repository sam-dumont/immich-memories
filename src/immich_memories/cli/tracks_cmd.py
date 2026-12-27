"""`tracks`: list and add the GPX, TCX and FIT files the app keeps."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Sequence
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

import click

from immich_memories.cli._helpers import (
    console,
    print_error,
    print_info,
    print_line,
    print_success,
)

if TYPE_CHECKING:
    from immich_memories.api.models import Asset
    from immich_memories.api.sync_client import SyncImmichClient
    from immich_memories.config.loader import Config
    from immich_memories.timeperiod import DateRange
    from immich_memories.tracks.library import Listing, TrackFile, TrackLibrary
    from immich_memories.tracks.reading import TrackProblem

_SAY_EVERY = 100
_CLOSED = "The app can't write in its tracks folder. Check who owns it and its permissions."

# Why the files of a folder are not used, by `FolderState`.
_TROUBLE = {
    "partly": "The app can't open a folder inside it. Check its permissions.",
    "closed": "The app can't open it. Check who owns it and its permissions.",
    "missing": "It is not there now.",
    "empty": "It is empty. If that is meant, take it out of `tracks.folders`.",
    "silent": "It doesn't answer.",
}


def register_tracks_commands(main: click.Group) -> None:
    """Register the `tracks` group on the main CLI group."""

    @main.group("tracks")
    def tracks() -> None:
        """Recorded tracks (GPX, TCX, FIT) from a watch, a bike computer or a phone.

        Files stay in the `tracks` folder beside your config, unchanged. Copying them there by hand does the same as `tracks add`. The setting `tracks.folders` names more folders, which the app only reads.
        """

    @tracks.command("list")
    def list_tracks() -> None:
        """List the track files of every folder, and the ones that can't be read.

        New files are read first, for a few seconds at most.
        """
        from immich_memories.tracks.library import TrackFolderClosed, track_library

        library = track_library()
        # Its listing says what is wrong with a folder that can't be made or opened.
        with suppress(TrackFolderClosed):
            library.ensure_folder()
        listing = library.refresh()
        _print_folders(library)
        _print_listing(library, listing)

    @tracks.command("scan")
    def scan() -> None:
        """Look for new, changed and deleted track files now, and read them all.

        The web app does this by itself every few minutes. Run it by hand, or on a schedule, where no web app runs. Exits 75 when another scan is running.
        """
        from immich_memories.tracks.library import SCAN_RUNNING_EXIT, ScanRunning, track_library

        library = track_library()
        try:
            library.scan(on_read=_say_progress)
        except ScanRunning:
            print_error("Another scan is running. Its result shows in `tracks list`.")
            raise SystemExit(SCAN_RUNNING_EXIT) from None
        _print_folders(library)
        listing = library.kept.listing()
        read = len(listing.tracks) + len(listing.duplicates)
        print_success(f"{read} track files, {len(listing.unreadable)} can't be used")
        _print_unread(listing)

    @tracks.command("add")
    @click.argument(
        "files",
        nargs=-1,
        required=True,
        type=click.Path(exists=True, path_type=Path),
    )
    def add(files: tuple[Path, ...]) -> None:
        """Copy GPX, TCX or FIT files into the app's folder.

        Give files, folders or zip files, as many as you like: one that can't be used never stops the others, and one already there is not added again. Exits 1 when some could not be used.
        """
        from immich_memories.tracks.library import track_library

        if _add_all(track_library(), files):
            raise SystemExit(1)


def _say_progress(read: int, of: int) -> None:
    if read % _SAY_EVERY == 0:
        print_info(f"{read} of {of} new files read")


def _add_all(library: TrackLibrary, sources: Sequence[Path]) -> int:
    """Add every file, name the refused ones, and sum up; how many were refused."""
    from rich.markup import escape

    from immich_memories.tracks.library import TrackFolderClosed, TrackLibraryFull
    from immich_memories.tracks.reading import TrackUnreadable
    from immich_memories.tracks.sources import payloads_in

    added = known = 0
    refused: Counter[TrackProblem] = Counter()
    full = False
    for number, (name, read) in enumerate(payloads_in(sources), start=1):
        try:
            is_new = library.add(read(), name).new
        except TrackUnreadable as error:
            refused[error.problem] += 1
            print_error(f"{escape(name)}: {problem_words(error.problem)}")
        except TrackLibraryFull:
            print_error("The tracks folder is full. Remove files you no longer need, then retry.")
            full = True
            break
        except TrackFolderClosed:
            print_error(_CLOSED)
            full = True
            break
        else:
            added, known = added + is_new, known + (not is_new)
        if not number % _SAY_EVERY:
            print_info(f"{number} files done")
    print_success(f"{added} added, {known} already there, {refused.total()} skipped")
    for problem, count in refused.most_common():
        print_info(f"Skipped, {problem_words(problem)}: {count}")
    if not (added or known or refused or full):
        print_error("No GPX, TCX or FIT files there.")
        return 1
    return refused.total() + full


def problem_words(problem: TrackProblem) -> str:
    """Why a file can't be used, in words."""
    from immich_memories.tracks.reading import MAX_TRACK_BYTES, TrackProblem

    return {
        TrackProblem.NOT_A_TRACK: "not a GPX, TCX or FIT file",
        TrackProblem.TOO_LARGE: f"larger than {MAX_TRACK_BYTES // 1024**2} MB, or too many points",
        TrackProblem.DAMAGED: "damaged, or not complete",
        TrackProblem.NO_ROUTE: "no positions with a time in it",
        TrackProblem.NOT_OUTDOORS: "an indoor or virtual ride; its places are not real",
        TrackProblem.NO_ACCESS: "can't be opened; check its permissions",
    }[problem]


def _print_folders(library: TrackLibrary) -> None:
    from rich.markup import escape

    for folder in library.folders():
        print_line(f"Folder: {escape(folder.path)}{'' if folder.own else ' (only read)'}")
        if folder.state in _TROUBLE:
            kept = f" {folder.away} files are remembered and not used." if folder.away else ""
            print_error(f"{_TROUBLE[folder.state]}{kept}")


def _print_unread(listing: Listing) -> None:
    if listing.waiting:
        print_info(f"{listing.waiting} files not read yet: `tracks scan` reads them all")
    if listing.ignored:
        print_error(f"{listing.ignored} more files are past the limit and not read")


def _print_listing(library: TrackLibrary, listing: Listing) -> None:
    from rich.markup import escape
    from rich.table import Table

    if not listing.files and not listing.away:
        print_info("No track files yet. Copy GPX, TCX or FIT files there, or use `tracks add`.")
        return
    if listing.tracks:
        table = Table()
        for column in ("Started", "Sport", "Distance", "Duration", "File"):
            table.add_column(column)
        for track in listing.tracks:
            table.add_row(*(escape(cell) for cell in _row(track)))
        console.print(table)
    for track in listing.duplicates:
        print_info(f"{escape(track.name)}: same activity as another file, not used")
    for track in listing.unreadable:
        if track.problem is not None:
            print_error(f"{escape(track.name)}: {problem_words(track.problem)}")
    _print_unread(listing)


def _row(track: TrackFile) -> Iterable[str]:
    first = track.spans[0]
    minutes = round(sum(span.seconds for span in track.spans) / 60)
    return (
        # The clock of the machine that runs this: a track file doesn't say its time zone.
        f"{datetime.fromtimestamp(first.start).astimezone():%Y-%m-%d %H:%M}",
        first.sport.replace("_", " "),
        f"{sum(span.metres for span in track.spans) / 1000:.1f} km",
        f"{minutes // 60}:{minutes % 60:02d}",
        track.name,
    )


def say_film_tracks(
    config: Config,
    sources: Iterable[Iterable[Asset] | None],
    shown: Iterable[str],
    attempt_dir: Path,
    *,
    span: DateRange,
    windows: Sequence[DateRange] | None,
    memory_type: str | None,
    subjects: Sequence[str],
    client: SyncImmichClient | None,
) -> None:
    """Match the kept tracks to a settled cut, and print one line when its period has any."""
    from immich_memories.tracks.film import find_film_tracks, tally_sentence

    tally = find_film_tracks(
        config,
        [asset for source in sources for asset in source or ()],
        windows=windows or (span,),
        memory_type=memory_type,
        subjects=subjects,
        shown=shown,
        client=client,
        attempt_dir=attempt_dir,
    )
    if tally is not None and (tally.found or tally.waiting or tally.away):
        print_info(tally_sentence(tally))
