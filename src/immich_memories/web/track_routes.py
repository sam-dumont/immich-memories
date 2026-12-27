"""The track files the app keeps: list them, add one, delete one."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response, UploadFile
from pydantic import BaseModel

from immich_memories.tracks.library import (
    TrackFile,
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

router = APIRouter(prefix="/api/v1/tracks", tags=["tracks"])

# A folder just filled by hand is read a few seconds at a time; the page asks again for the rest.
_LIST_BUDGET_S = 3.0
Library = Annotated[TrackLibrary, Depends(track_library)]


class Track(BaseModel):
    """One file. `problem` is a reason code when it gives no route; `duplicate` when another
    file holds the same activity and is used instead."""

    id: str
    name: str
    size: int
    kind: str | None = None
    sport: str = ""
    started: datetime | None = None
    seconds: float = 0
    metres: float = 0
    duplicate: bool = False
    problem: TrackProblem | None = None


class Tracks(BaseModel):
    """What the folder holds. `waiting` files are not read yet: ask again. `closed` when the app
    may not open the folder, or one inside it."""

    folder: str
    tracks: list[Track]
    waiting: int
    ignored: int
    closed: bool = False


class AddedTrack(BaseModel):
    """`new` is False when the same activity was already kept, and nothing was written."""

    track: Track
    new: bool


def _track(file: TrackFile, *, duplicate: bool = False) -> Track:
    return Track(
        id=file.id,
        name=file.name,
        size=file.size,
        kind=file.kind,
        sport=file.spans[0].sport if file.spans else "",
        started=datetime.fromtimestamp(file.spans[0].start, tz=UTC) if file.spans else None,
        seconds=sum(span.seconds for span in file.spans),
        metres=sum(span.metres for span in file.spans),
        duplicate=duplicate,
        problem=file.problem,
    )


@router.get("", response_model=Tracks)
def list_tracks(library: Library) -> Tracks:
    """Every track file, newest activity first, then the ones that can't be used."""
    listing = library.refresh(budget_seconds=_LIST_BUDGET_S)
    return Tracks(
        folder=str(library.folder),
        tracks=[
            *(_track(file) for file in reversed(listing.tracks)),
            *(_track(file, duplicate=True) for file in listing.duplicates),
            *(_track(file) for file in listing.unreadable),
        ],
        waiting=listing.waiting,
        ignored=listing.ignored,
        closed=listing.closed,
    )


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
    return AddedTrack(track=_track(added.track), new=added.new)


@router.delete("/{track_id}", status_code=204)
def delete_track(track_id: str, library: Library) -> Response:
    """Delete one file from the folder for good, with any copy of it."""
    try:
        deleted = library.delete(track_id)
    except TrackFolderClosed:
        raise HTTPException(409, "closed") from None
    if not deleted:
        raise HTTPException(404, "No such track.")
    return Response(status_code=204)
