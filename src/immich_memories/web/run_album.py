"""Make an Immich album of a run's cut from the run page, as `runs album` does."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from immich_memories.config.loader import Config
from immich_memories.operations.cut_album import AlbumStepError, make_cut_album
from immich_memories.web.dependencies import current_config
from immich_memories.web.run_upload import ClientOpener, immich_opener

router = APIRouter(prefix="/api/v1/runs", tags=["runs"])


class AlbumRequest(BaseModel):
    # Photos only, for frames that cannot play video: each video goes in as a still.
    photos_only: bool = False


class MadeAlbum(BaseModel):
    album_id: str
    album_url: str | None
    name: str
    created: bool
    added: int
    already_there: int
    refused: int
    film_included: bool
    # The cut's videos in the album as stills, stacked under each video in Immich.
    stills: int


@router.post("/{run_id}/album", response_model=MadeAlbum)
def make_run_album(
    run_id: str,
    request: AlbumRequest,
    config: Annotated[Config, Depends(current_config)],
    open_client: Annotated[ClientOpener, Depends(immich_opener)],
) -> MadeAlbum:
    """Make the cut's album in Immich, or add what is new to the one this run already made."""
    try:
        with open_client() as client:
            album = make_cut_album(config, run_id, photos_only=request.photos_only, client=client)
    except AlbumStepError as refusal:
        raise HTTPException(refusal.status, str(refusal)) from refusal
    return MadeAlbum(
        album_id=album.album_id,
        album_url=config.immich.album_url(album.album_id),
        name=album.name,
        created=album.created,
        added=album.added,
        already_there=album.already_there,
        refused=album.refused,
        film_included=album.film_included,
        stills=album.stills_made + album.stills_reused,
    )
