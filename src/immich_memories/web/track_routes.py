"""The track files the app keeps: list them, add one, delete one."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel

from immich_memories.tracks.files import FolderState, TrackFile
from immich_memories.tracks.library import (
    TrackFolderClosed,
    TrackLibrary,
    TrackLibraryFull,
    track_library,
)
from immich_memories.tracks.reading import (
    MAX_TRACK_BYTES,
    ONE_AT_A_TIME,
    TrackProblem,
    TrackUnreadable,
)
from immich_memories.tracks.scanning import MAX_TRACK_FILES
from immich_memories.web.schemas import Paged
from immich_memories.web.track_scans import TrackScans, track_scans

router = APIRouter(prefix="/api/v1/tracks", tags=["tracks"])

Library = Annotated[TrackLibrary, Depends(track_library)]


def scans() -> TrackScans:
    """This process's timed scans."""
    return track_scans


Scans = Annotated[TrackScans, Depends(scans)]


class Track(BaseModel):
    """One file. `problem` is a reason code when it gives no route; `duplicate` when another
    file holds the same activity and is used instead. `own` when it is in the app's own folder,
    the only one files are deleted from."""

    id: str
    name: str
    folder: str
    own: bool
    size: int
    kind: str | None = None
    sport: str = ""
    started: datetime | None = None
    seconds: float = 0
    metres: float = 0
    duplicate: bool = False
    problem: TrackProblem | None = None


class Folder(BaseModel):
    """One folder the app reads. `away` files are remembered but not used, because the last look
    didn't find the folder, or the one inside it that held them. No `state` before the first."""

    path: str
    own: bool
    state: FolderState | None
    files: int
    away: int
    looked_at: datetime | None


class Tracks(Paged):
    """A page of the files, newest activity first, then the ones that can't be used."""

    tracks: list[Track]
    # Files that match, on all pages.
    total: int
    # What `year` and `sport` can be.
    years: list[int]
    sports: list[str]


class TrackStatus(BaseModel):
    """The folders and how far the reading is. `waiting` files are found and not read yet,
    `ignored` ones are past the limit. `failed` when the last scan ended with an error."""

    folders: list[Folder]
    waiting: int
    ignored: int
    limit: int
    scanning: bool
    failed: bool


class AddedTrack(BaseModel):
    """`new` is False when the same activity was already kept, and nothing was written."""

    track: Track
    new: bool


def _track(file: TrackFile, library: TrackLibrary, *, duplicate: bool = False) -> Track:
    first = file.spans[0] if file.spans else None
    return Track(
        id=file.id,
        name=file.name,
        folder=file.folder,
        own=file.folder == str(library.folder),
        size=file.size,
        kind=file.kind,
        sport=first.sport if first else "",
        started=_time(first.start) if first else None,
        seconds=sum(span.seconds for span in file.spans),
        metres=sum(span.metres for span in file.spans),
        duplicate=duplicate,
        problem=file.problem,
    )


def _time(seconds: float | None) -> datetime | None:
    return None if seconds is None else datetime.fromtimestamp(seconds, tz=UTC)


@router.get("", response_model=Tracks)
def list_tracks(
    library: Library,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    year: Annotated[int | None, Query(ge=1970, le=2200)] = None,
    sport: str | None = None,
) -> Tracks:
    """The files that were read, a page at a time, of one year or one sport if asked."""
    page = library.kept.page(offset=offset, limit=limit, year=year, sport=sport)
    years, sports = library.kept.years_and_sports()
    return Tracks(
        tracks=[_track(file, library, duplicate=again) for file, again in page.files],
        total=page.total,
        next_offset=offset + limit if page.total > offset + limit else None,
        years=years,
        sports=sports,
    )


@router.get("/status", response_model=TrackStatus)
def track_status(library: Library, scans: Scans) -> TrackStatus:
    """The folders as the last look found them, and whether files are being read."""
    waiting, ignored, _ = library.kept.unused()
    return TrackStatus(
        folders=[
            Folder(
                path=folder.path,
                own=folder.own,
                state=folder.state,
                files=folder.files,
                away=folder.away,
                looked_at=_time(folder.looked_at),
            )
            for folder in library.folders()
        ],
        waiting=waiting,
        ignored=ignored,
        limit=MAX_TRACK_FILES,
        scanning=scans.running,
        failed=scans.failed,
    )


@router.post("/scan", status_code=202)
def scan_now(scans: Scans) -> Response:
    """Look at the folders now and read what is new, in the background: `/status` says how far."""
    scans.ask()
    return Response(status_code=202)


@router.post("", response_model=AddedTrack, status_code=201)
def add_track(file: UploadFile, library: Library, response: Response) -> AddedTrack:
    """Keep one GPX, TCX or FIT file. 200 when its activity was already there, 422 with a reason code."""
    try:
        # Uploads come in together, and each would hold 25 MB while it waits for its turn.
        with ONE_AT_A_TIME:
            added = library.add(file.file.read(MAX_TRACK_BYTES + 1), file.filename or "")
    except TrackUnreadable as refused:
        status = 413 if refused.problem is TrackProblem.TOO_LARGE else 422
        raise HTTPException(status, str(refused.problem)) from None
    except TrackLibraryFull:
        raise HTTPException(409, "full") from None
    except TrackFolderClosed:
        raise HTTPException(409, "closed") from None
    if not added.new:
        response.status_code = 200
    return AddedTrack(track=_track(added.track, library), new=added.new)


@router.delete("/{track_id}", status_code=204)
def delete_track(track_id: str, library: Library) -> Response:
    """Delete one file from the app's own folder for good, with any copy of it there."""
    try:
        deleted = library.delete(track_id)
    except TrackFolderClosed:
        raise HTTPException(409, "closed") from None
    if not deleted:
        raise HTTPException(404, "No such track.")
    return Response(status_code=204)
