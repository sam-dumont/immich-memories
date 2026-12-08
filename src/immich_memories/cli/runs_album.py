"""`runs album`, and `generate --create-album`: a saved cut becomes an Immich album.

Both call `operations.cut_album.make_cut_album`, as the run page's Make an album does.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import click

from immich_memories.cli._helpers import print_error, print_info, print_success, print_warning

if TYPE_CHECKING:
    from immich_memories.config.loader import Config
    from immich_memories.operations.cut_album import CutAlbum


@dataclass(frozen=True)
class AlbumRequest:
    """`generate --create-album`: make the cut's album once the run is kept."""

    photos_only: bool = False


def album_request(create_album: bool, photos_only: bool, *, dry_run: bool) -> AlbumRequest | None:
    """The album `generate` was asked for, or None; `--photos-only` alone is a mistake."""
    if photos_only and not create_album:
        raise click.UsageError("--photos-only shapes the album: use it with --create-album.")
    if create_album and dry_run:
        raise click.UsageError(
            "--create-album needs a cut and --dry-run stops before one: use --no-render."
        )
    return AlbumRequest(photos_only=photos_only) if create_album else None


def print_album(config: Config, album: CutAlbum) -> None:
    """What the album step did, in one or two lines."""
    verb = "Made the album" if album.created else "Added to the album"
    print_success(
        f"{verb} {album.name!r}: {_count(album.added, 'new item')}"
        + (f", {album.already_there} already there" if album.already_there else ""),
        highlight=False,
    )
    if stills := album.stills_made + album.stills_reused:
        reused = album.stills_reused
        kept = (
            ""
            if not reused
            else ", kept from before"
            if reused == stills
            else f", {reused} kept from before"
        )
        print_info(f"{_count(stills, 'video')} as a still, stacked under the video{kept}")
    if link := config.immich.album_url(album.album_id):
        click.echo(link)
    if album.refused:
        print_warning(
            f"Immich would not take {_count(album.refused, 'picture')}: "
            "the key may not reach another account's pictures."
        )


def _count(n: int, noun: str) -> str:
    return f"{n} {noun}{'' if n == 1 else 's'}"


def album_after_generate(
    config: Config, client: Any, run_id: str | None, request: AlbumRequest
) -> None:
    """`generate --create-album`: the album of the run just kept, or exit 1 saying why.

    The cut, and any film, are saved by now: a failed album step says how to try again.
    """
    from immich_memories.operations.cut_album import AlbumStepError, make_cut_album

    if not run_id:
        print_error("The album step failed: no run was kept, so there is no cut to make it of.")
        sys.exit(1)
    try:
        album = make_cut_album(config, run_id, photos_only=request.photos_only, client=client)
    except AlbumStepError as error:
        print_error(str(error))
        print_info(f"The run is kept: `immich-memories runs album {run_id}` tries again.")
        sys.exit(1)
    print_album(config, album)


def register_album_command(runs: click.Group) -> None:
    """Add `runs album` to the `runs` group."""

    @runs.command("album")
    @click.argument("run_id")
    @click.option(
        "--photos-only",
        is_flag=True,
        default=False,
        help=(
            "Photos only, for frames that can't play video: each video goes in as a still, "
            "stacked under it in Immich"
        ),
    )
    def runs_album(run_id: str, photos_only: bool) -> None:
        """Make an Immich album of RUN_ID's cut: the pictures it picked, and its film once uploaded.

        `runs story RUN_ID` reads the cut first. The album is named after the film's title and
        kept on the run: running this again adds to the same album, and only what is new goes
        in. An album of your own with the same name is never touched, and the pictures stay
        free for every later film and album. With --photos-only each video becomes one still,
        uploaded once and stacked under its video.
        """
        from immich_memories.cli._runs_reading import RunNotFound, resolve_attempt
        from immich_memories.cli.runs_upload import immich_client
        from immich_memories.config import get_config
        from immich_memories.db import open_store
        from immich_memories.operations.cut_album import AlbumStepError, make_cut_album
        from immich_memories.tracking import RunDatabase

        config = get_config()
        try:
            resolved, _ = resolve_attempt(RunDatabase(open_store(config)), run_id)
        except RunNotFound as exc:
            print_error(str(exc))
            sys.exit(1)
        try:
            with immich_client(config) as client:
                album = make_cut_album(config, resolved, photos_only=photos_only, client=client)
        except AlbumStepError as error:
            print_error(str(error))
            sys.exit(1)
        print_album(config, album)
