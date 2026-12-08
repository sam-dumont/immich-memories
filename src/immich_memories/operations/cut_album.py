"""A saved cut as an Immich album: the pictures it picked, and its film once Immich holds it.

`runs album`, `generate --create-album` and the run page's Make an album all end in
`make_cut_album`. The rules it keeps:

- the album is named after the film's title, in the film's language, as its upload is
  described, and carries the film's one-sentence summary when there is one;
- one album per run, kept on the run by id. Making it again adds to that album; an album
  found by name is never joined, so a person's own album with the same title is left alone;
- nothing is excluded: a picture in this album can be picked for any later film or album;
- an album is not a film, so the run's `output_path` and what counts as made stay as they are;
- Immich already holding a picture in the album makes adding it again a no-op;
- a video goes in as itself; with `photos_only` it goes in as a still, stacked under the video
  (`operations.album_stills`).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx

from immich_memories.api.immich import ImmichAPIError
from immich_memories.api.models import AssetType
from immich_memories.db import open_store
from immich_memories.operations.album_stills import (
    AlbumStills,
    StillRefused,
    VideoShot,
    album_stills,
    video_shots,
)
from immich_memories.operations.cut_revisions import pool_assets
from immich_memories.operations.film_labelling import AlbumWords, album_words_for_run
from immich_memories.operations.film_storyboard import film_carriers, film_edits_of_run
from immich_memories.operations.run_index import attempt_dir_for_run
from immich_memories.tracking import RunDatabase

if TYPE_CHECKING:
    from immich_memories.config.loader import Config
    from immich_memories.db import Store

_HTTP_FORBIDDEN = 403


class AlbumStepError(Exception):
    """The album was not made or filled; `status` is the HTTP answer the run page shows."""

    def __init__(self, message: str, status: int = 409) -> None:
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class CutAlbum:
    """What the album step did."""

    album_id: str
    name: str
    # A new album; False when the run's album was added to.
    created: bool
    added: int
    already_there: int
    # Pictures Immich would not take, such as another account's that this key cannot reach.
    refused: int
    film_included: bool
    # Stills uploaded for the cut's videos this time, and ones uploaded before and reused.
    stills_made: int = 0
    stills_reused: int = 0


def album_asset_ids(
    attempt_dir: Path, edits: Mapping[str, Any] | None, *, photos_only: bool
) -> list[str]:
    """The cut's pictures in the order they were taken, each once.

    A Live Photo goes in as its photo: the burst a shot stitches, every photo of it. A video
    goes in as the original asset; with `photos_only` it stays out, and `make_cut_album` puts
    its still in instead.
    """
    pool = pool_assets(attempt_dir)
    picked: dict[str, None] = {}
    for row in film_carriers(attempt_dir, edits):
        asset_id = str(row.get("asset_id") or "")
        members = [str(member) for member in row.get("members") or ()]
        for picture in members if asset_id in members else [asset_id]:
            if picture and not (photos_only and _is_video(picture, row, pool)):
                picked[picture] = None
    return list(picked)


def _is_video(asset_id: str, row: Mapping[str, Any], pool: Mapping[str, Any]) -> bool:
    asset = pool.get(asset_id)
    if asset is not None:
        return asset.type == AssetType.VIDEO
    return str(row.get("kind") or "") == "video"


def make_cut_album(
    config: Config,
    run_id: str,
    *,
    photos_only: bool,
    client: Any,
    store: Store | None = None,
) -> CutAlbum:
    """Make the run's album in Immich, or add to the one it already has, and keep its id.

    The uploaded film goes in next to its pictures unless `photos_only`, which also puts a still
    of each video in, stacked under it in Immich. Raises
    `AlbumStepError` for an unknown run, a run with no cut, a cut with nothing to add, or
    an Immich that refused; the message names the album step and no setting.
    """
    db = RunDatabase(store or open_store(config))
    run = db.get_run(run_id)
    if run is None:
        raise AlbumStepError("Run not found. It may have been removed.", 404)
    attempt = attempt_dir_for_run(run_id, store=db.store)
    if attempt is None:
        raise AlbumStepError(f"Run {run_id} left no cut to make an album of.")
    edits = film_edits_of_run(db.store, run, attempt)
    wanted = album_asset_ids(attempt, edits, photos_only=photos_only)
    shots = video_shots(attempt, edits) if photos_only else []
    film = run.immich_asset_id if run.immich_asset_id and not photos_only else None
    if film and film not in wanted:
        wanted.append(film)
    if not wanted and not shots:
        raise AlbumStepError("The cut has no pictures to put in an album.")
    stills = _stills(config, client, attempt, run_id, shots)
    wanted += [still for still in stills.ids if still not in wanted]
    words = album_words_for_run(config, run, store=db.store)
    try:
        album_id, created = _the_runs_album(client, run.immich_album_id, words)
        if created:
            # Kept before the pictures go in: a failure past here still adds to this album.
            db.record_album(run_id, album_id)
        answers = client.add_assets_to_album(album_id, wanted)
    except (ImmichAPIError, httpx.HTTPError) as error:
        raise AlbumStepError(_refusal(error), 502) from error
    added, already, refused = _tally(answers, wanted)
    return CutAlbum(
        album_id=album_id,
        name=words.name,
        created=created,
        added=added,
        already_there=already,
        refused=refused,
        film_included=film is not None,
        stills_made=stills.made,
        stills_reused=stills.reused,
    )


def _stills(
    config: Config, client: Any, attempt: Path, run_id: str, shots: Sequence[VideoShot]
) -> AlbumStills:
    """The videos' stills, before any album: a failure here leaves Immich's albums untouched."""
    if not shots:
        return AlbumStills(ids=(), made=0, reused=0)
    try:
        return album_stills(config, client, attempt, run_id, shots)
    except StillRefused as refused:
        raise AlbumStepError(
            f"The album step failed: {refused}, so its still was not made. Try again.", 502
        ) from refused
    except (ImmichAPIError, httpx.HTTPError) as error:
        if getattr(error, "status_code", None) == _HTTP_FORBIDDEN:
            raise AlbumStepError(
                "The album step failed: the Immich key may not make the stills of the cut's "
                "videos (a photos-only album needs asset.download, asset.upload and "
                "stack.create).",
                502,
            ) from error
        raise AlbumStepError(_refusal(error), 502) from error
    except (OSError, ValueError) as error:
        raise AlbumStepError(
            "The album step failed: a still of the cut's videos could not be made "
            f"({type(error).__name__}). Try again.",
            502,
        ) from error


def _the_runs_album(client: Any, stored: str | None, words: AlbumWords) -> tuple[str, bool]:
    """The run's own album when Immich still has it, else a new one."""
    existing = {
        str(album.get("id"))
        for album in client.get_albums() or ()
        if isinstance(album, dict) and album.get("id")
    }
    if stored and stored in existing:
        return stored, False
    album_id = client.create_album(words.name, words.description)
    if album_id in existing:
        # A create retried after a lost answer looks its album up by name; one that was there
        # before this step is somebody's own, and stays untouched.
        raise AlbumStepError(
            "The album step stopped: Immich answered with an album that already existed. "
            "Nothing was added to it; try again.",
            502,
        )
    return album_id, True


def _tally(answers: Sequence[Mapping[str, Any]], wanted: Sequence[str]) -> tuple[int, int, int]:
    """Added, already in the album, refused, from Immich's answer for each id."""
    if not answers:
        # An Immich that answers with no rows took the request: count every id as added.
        return len(wanted), 0, 0
    added = sum(1 for row in answers if row.get("success"))
    already = sum(
        1 for row in answers if not row.get("success") and row.get("error") == "duplicate"
    )
    return added, already, len(answers) - added - already


def _refusal(error: Exception) -> str:
    """Why Immich refused, by status and kind: the error text can carry the server address."""
    status = getattr(error, "status_code", None)
    if status == _HTTP_FORBIDDEN:
        return (
            "The album step failed: the Immich key may not create albums or add to them "
            "(it needs album.create, album.read and albumAsset.create)."
        )
    said = f"HTTP {status}" if status else type(error).__name__
    return f"The album step failed: Immich could not make or fill the album ({said})."
