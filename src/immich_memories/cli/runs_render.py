"""`runs render`: render a saved cut, or one of its revisions, without selecting again.

It takes `generate`'s output flags under the same names and ends in the same engine
(`generate_saved_cut.render_saved_cut` → `generate_memory`), the road the web client's export
takes too. `generate --no-render` followed by `runs render` is a cut and its film in two steps.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import get_args

import click

from immich_memories.cli._generate_display import saved_path_line
from immich_memories.cli._helpers import print_error, print_success
from immich_memories.cli._runs_reading import RunNotFound, resolve_attempt
from immich_memories.cli.lost_shots import warn_of_lost_shots
from immich_memories.cli.progress_file import write_progress
from immich_memories.cli.render_progress import render_progress
from immich_memories.cli.termination import stop_on_signals
from immich_memories.cli.unfinished_period import check_unfinished_period
from immich_memories.config.models.render import FadeColor, TitleStyleMode, normalize_transition
from immich_memories.generate_saved_cut import CutRenderRequest, render_saved_cut, saved_window
from immich_memories.operations.cut_revisions import read_revisions
from immich_memories.operations.revision_render import RenderUnavailable


def register_render_command(runs: click.Group) -> None:
    """Add `runs render` to the `runs` group."""

    @runs.command("render")
    @click.argument("run_id", required=False)
    @click.option(
        "--revision", type=int, default=None, help="Render this saved revision of the cut"
    )
    @click.option("--title", default=None, help="Title card text (default: as generate decides)")
    @click.option("--subtitle", default=None, help="Title card subtitle")
    @click.option(
        "--llm-title/--no-llm-title",
        default=None,
        help=(
            "Title the film again instead of keeping the cut's title: a period, people, "
            "birthday, holiday or on-this-day film from its facts, any other film by the "
            "model (experimental). --no-llm-title titles it again without the model"
        ),
    )
    @click.option(
        "--transition",
        type=click.Choice(["smart", "crossfade", "cut", "dip", "none"]),
        default=None,
        callback=lambda _ctx, _param, value: normalize_transition(value) if value else value,
        help="How shots join (default: saved cut; none is deprecated, use cut)",
    )
    @click.option(
        "--fade-color",
        type=click.Choice(get_args(FadeColor)),
        default=None,
        help="What titles and cards fade through (default: title_screens.fade_color)",
    )
    @click.option(
        "--title-style",
        type=click.Choice(get_args(TitleStyleMode)),
        default=None,
        help="Title style for this render (default: title_screens.style_mode)",
    )
    @click.option(
        "--resolution",
        type=click.Choice(["auto", "4k", "1080p", "720p"]),
        default=None,
        help="Output resolution (default: from config)",
    )
    @click.option(
        "--orientation",
        type=click.Choice(["landscape", "portrait", "square", "auto"]),
        default=None,
        help="Output orientation (default: auto, follows the saved cut)",
    )
    @click.option(
        "--scale-mode",
        type=click.Choice(["blur", "fit", "faces", "crop", "auto"]),
        default=None,
        help="How a picture of another shape fills the frame: blurred background, black bars, "
        "a photo that fills the screen around the people in it, a photo cropped around its faces, or "
        "crop when it has faces (default: from config; with nothing there, as the cut was made)",
    )
    @click.option(
        "--format",
        "output_format",
        type=click.Choice(["mp4", "h265", "prores"]),
        default=None,
        help="Output format override, as generate takes it (default: config value)",
    )
    @click.option(
        "--quality",
        type=click.Choice(["high", "medium", "low"]),
        default=None,
        help="Output quality: high, medium (balanced), low (fast); default: from config",
    )
    @click.option(
        "--music",
        default=None,
        help="A track to use, 'auto' to choose as configured, 'recordings' for the music recorded there, or 'song' for one song",
    )
    @click.option("--no-music", is_flag=True, default=False, help="Render without a music track")
    @click.option(
        "--original-audio/--no-original-audio",
        default=True,
        help="Keep recordings from videos and Live Photos (default: on); off leaves only music",
    )
    @click.option(
        "--music-volume",
        type=float,
        default=1.0,
        show_default=True,
        help="Music volume from 0.0 to 1.0",
    )
    @click.option(
        "--add-date/--no-add-date",
        default=None,
        help="Caption each clip with its date (default: defaults.add_date, on)",
    )
    @click.option(
        "--add-place/--no-add-place",
        default=None,
        help="Caption each clip with its place (default: defaults.add_place, on)",
    )
    @click.option(
        "--privacy-mode",
        is_flag=True,
        default=False,
        help="Demo mode: blur every clip frame, scramble the audio, fake the person names",
    )
    @click.option(
        "--upload-to-immich/--no-upload-to-immich",
        default=None,
        help="Upload the film to Immich after rendering, or keep it local for this run "
        "(default: upload.enabled)",
    )
    @click.option("--album", default=None, help="Immich album for the upload")
    @click.option(
        "--allow-unfinished-period",
        is_flag=True,
        default=False,
        help="Render this run although its period is not over yet; asked again on every "
        "render, never kept with the run",
    )
    @click.option(
        "--progress-file",
        type=click.Path(dir_okay=False, path_type=Path),
        default=None,
        help="Keep the render's progress in this JSON file, for a watcher such as the web client",
    )
    def runs_render(
        run_id: str | None, revision: int | None, progress_file: Path | None, **options
    ) -> None:
        """Render a finished cut, or one of its saved revisions, through the same engine as generate.

        With no RUN_ID the most recent completed run is rendered. Revisions are the ones the web
        client saved (`--revision 2`); without one, the cut renders as it was chosen.
        """
        from immich_memories.api.access_clients import AccessBoundClient
        from immich_memories.config import get_config
        from immich_memories.db import open_store
        from immich_memories.tracking import RunDatabase

        config = get_config()
        db = RunDatabase(open_store(config))
        try:
            resolved, attempt = resolve_attempt(db, run_id)
        except RunNotFound as exc:
            print_error(str(exc))
            sys.exit(1)
        chosen = None
        if revision is not None:
            chosen = next((r for r in read_revisions(attempt) if r.number == revision), None)
            if chosen is None:
                print_error(f"Run {resolved} has no revision {revision}.")
                sys.exit(1)
        from immich_memories.generate_captions import resolve_caption_overlays
        from immich_memories.generate_music import music_turned_off
        from immich_memories.music_choice import music_file, plays_recordings

        add_date, add_place = resolve_caption_overlays(
            config, add_date=options["add_date"], add_place=options["add_place"]
        )
        request = CutRenderRequest(
            title=options["title"],
            subtitle=options["subtitle"],
            llm_title=options["llm_title"],
            transition=options["transition"],
            fade_color=options["fade_color"],
            title_style=options["title_style"],
            output_resolution=options["resolution"],
            output_orientation=options["orientation"],
            scale_mode=options["scale_mode"],
            output_format=options["output_format"],
            quality=options["quality"],
            add_date_overlay=add_date,
            add_place_overlay=add_place,
            privacy_mode=options["privacy_mode"],
            music_path=music_file(options["music"]),
            recorded_music=plays_recordings(options["music"]),
            music_volume=options["music_volume"],
            no_music=music_turned_off(config, music=options["music"], no_music=options["no_music"]),
            original_audio=options["original_audio"],
            upload=config.upload.wanted(options["upload_to_immich"]),
            album=options["album"],
        )
        run = db.get_run(resolved)
        if run is None:
            print_error(f"Run {resolved} is not in the run database.")
            sys.exit(1)
        # Each render asks again: an override given to the run's first film is not kept.
        check_unfinished_period(
            run.memory_type,
            [saved_window(run)],
            allowed=options["allow_unfinished_period"],
            progress_file=progress_file,
        )
        with (
            stop_on_signals(),
            AccessBoundClient(config.immich) as client,
            render_progress(progress_file) as report,
        ):
            try:
                path = render_saved_cut(
                    config=config,
                    client=client,
                    run=run,
                    attempt_dir=attempt,
                    revision=chosen,
                    request=request,
                    progress_callback=report,
                )
            except (RenderUnavailable, ValueError) as exc:
                print_error(str(exc))
                sys.exit(1)
        warn_of_lost_shots(config, attempt)
        write_progress(progress_file, {"done": True, "fraction": 1.0, "output_path": str(path)})
        print_success(saved_path_line(path), highlight=False)
