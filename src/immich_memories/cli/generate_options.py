"""The flags `generate` takes, grouped by the part of the run each one decides.

Click builds `--help` — and `make docs-cli` builds the CLI reference — from the
order the options were applied, so each group is a contiguous slice of the stack
`generate` used to carry and the groups are applied in that same order. Resorting
them resorts the documentation.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any, TypeVar, get_args

import click

from immich_memories.cli._flags import calendar_day, output_path
from immich_memories.cli.generate_resolution import SHORT_FORM_SECONDS
from immich_memories.cli.thin_film import decline_thin_option
from immich_memories.config.models.render import FadeColor, normalize_transition
from immich_memories.memory_types.registry import OFFERED_MEMORY_TYPES

FC = TypeVar("FC", bound=Callable[..., Any])

PHOTOS_ONLY_HELP = (
    "With --create-album: photos only, for frames that can't play video; each video goes in "
    "as a still, stacked under it in Immich"
)


def _retired_transition(
    _ctx: click.Context, _param: click.Parameter, value: str | None
) -> str | None:
    """`--transition none` keeps working as the `cut` it always was, with a warning."""
    return None if value is None else normalize_transition(value)


def _apply(command: Any, options: list[Any]) -> Any:
    """Apply option decorators so `--help` lists them in the order written here.

    Click reverses `__click_params__` when it builds the command, so decorators
    read top to bottom. A list read front to back has to be applied backwards to
    land in the same order.
    """
    for option in reversed(options):
        command = option(command)
    return command


def _account_names(_ctx: click.Context, _param: click.Parameter, value: str | None) -> tuple:
    if value is None:
        return ()
    names = tuple(name.strip() for name in value.split(",") if name.strip())
    if not names:
        raise click.BadParameter("name at least one account", param_hint="'--accounts'")
    return names


def scope_options(command: FC) -> FC:
    """What the memory covers: the window to search, and whose memory it is."""
    options = [
        click.option(
            "--year", "-y", type=int, help="Year to generate video for (calendar year by default)"
        ),
        click.option("--start", type=str, help="Start date (YYYY-MM-DD)"),
        click.option("--end", type=str, help="End date (use with --start)"),
        click.option("--period", type=str, help="Period from start date (e.g., 6m, 1y, 2w)"),
        click.option(
            "--birthday",
            "-b",
            is_flag=False,
            flag_value="auto",
            default=None,
            help=(
                "Run the year from one birthday to the next; with --years-back, only the birthdays "
                "(reads Immich's birth date, or override with MM-DD, e.g. 03-15)"
            ),
        ),
        click.option(
            "--from-album",
            "from_album",
            type=str,
            default=None,
            help="Generate from an Immich album (name or ID) instead of a date range",
        ),
        click.option(
            "--subject",
            type=str,
            default=None,
            help=(
                "With --from-album: what the album was curated for, in your words. Every "
                "picture then stands on that subject, a loaf in a bread album included, and "
                "every year the album holds gets a shot. Needs a model reader"
            ),
        ),
        click.option(
            "--ask",
            type=str,
            default=None,
            help=(
                'Highly experimental: the film in a sentence, e.g. "our cat along the '
                'years". Read by the configured model reader against your prepared library; '
                "the translation is printed first. Needs tier: full"
            ),
        ),
        click.option(
            "--ask-trace",
            type=click.Path(dir_okay=False, path_type=Path),
            default=None,
            help=(
                "With --ask: keep the translation (the trace, the pool counts, the rule preview, "
                "the verdict) in this JSON file, for a watcher such as the web client"
            ),
        ),
        click.option(
            "--person",
            "-p",
            type=str,
            multiple=True,
            help="Person name, or a UUID for exactly one person (repeatable)",
        ),
        click.option(
            "--people-expression",
            "person_expression",
            type=str,
            default=None,
            help='Grouped people condition, e.g. ("Person A" OR "Person B") AND "Person C". '
            "Use exact library names; read per picture: every named person must be "
            "recognised on the same picture, not just somewhere nearby.",
        ),
        click.option(
            "--group",
            "group_label",
            type=str,
            default=None,
            help="A label saved with `people group add`, resolved like --people-expression "
            "(mutually exclusive with it, --person and --person-match)",
        ),
        click.option(
            "--person-match",
            type=click.Choice(["and", "or"]),
            default="and",
            show_default=True,
            help=(
                "With several --person values, require everyone recognised on the same "
                "picture (and) or accept any named person on it (or)"
            ),
        ),
        click.option(
            "--accounts",
            type=str,
            default=None,
            callback=_account_names,
            help=(
                "Immich accounts the film reads, comma-separated: primary plus names under "
                "immich.accounts, e.g. primary,partner. Default: the primary alone"
            ),
        ),
        click.option(
            "--memory-type",
            type=click.Choice([memory_type.value for memory_type in OFFERED_MEMORY_TYPES]),
            default=None,
            help="Memory type preset (album takes its pool from --from-album)",
        ),
        click.option(
            "--holiday",
            type=str,
            default=None,
            help="Holiday name or MM-DD (use with --memory-type holiday)",
        ),
        click.option(
            "--season",
            type=click.Choice(["spring", "summer", "fall", "autumn", "winter"]),
            default=None,
            help="Season (use with --memory-type season)",
        ),
        click.option(
            "--month",
            type=int,
            default=None,
            help="Month 1-12 (with --year, generates that month; selects trip by month)",
        ),
        click.option(
            "--hemisphere",
            type=click.Choice(["north", "south"]),
            default="north",
            help="Hemisphere for season calculation",
        ),
    ]
    return _apply(command, options)


def output_options(command: FC) -> FC:
    """The file that comes out: its shape, its quality, its soundtrack, its path."""
    options = [
        click.option(
            "--duration",
            "-d",
            type=int,
            default=None,
            help="Target duration in seconds (default: fitted to the material the period holds)",
        ),
        click.option(
            "--short-form",
            type=click.Choice(SHORT_FORM_SECONDS),
            default=None,
            help="Short-form preset: sets the duration and makes the video vertical",
        ),
        click.option(
            "--orientation",
            type=click.Choice(["landscape", "portrait", "square", "auto"]),
            default="auto",
            help="Output orientation (default: output.orientation, auto follows the pictures)",
        ),
        click.option(
            "--scale-mode",
            "-s",
            type=click.Choice(["blur", "fit", "faces", "crop", "auto"]),
            default=None,
            help="How a picture of another shape fills the frame: blurred background, black bars, "
            "a photo that fills the screen around the people in it, a photo cropped around its faces, "
            "or crop when it has faces (default: from config; with nothing there, faces when effects "
            "are on, and blur when they are off)",
        ),
        click.option(
            "--fade-color",
            type=click.Choice(get_args(FadeColor)),
            default=None,
            help="What titles and cards fade through (default: title_screens.fade_color)",
        ),
        click.option(
            "--transition",
            "-t",
            type=click.Choice(["smart", "cut", "crossfade", "dip", "none"]),
            default=None,
            callback=_retired_transition,
            help="How shots join: smart cuts inside a moment, fades between moments and dips to "
            "the fade colour at chapters (default: config value; with nothing written there, "
            "straight cuts and a few drawn joins when effects are on, smart when they are off; "
            "none is deprecated, use cut)",
        ),
        click.option(
            "--resolution",
            "-r",
            type=click.Choice(["auto", "4k", "1080p", "720p"]),
            default=None,
            help="Output resolution (default: config value, 'auto' to match source clips)",
        ),
        click.option(
            "--music-volume",
            type=float,
            default=1.0,
            help="Music volume 0.0-1.0 (default: 1.0); clips with sound lower it by themselves",
        ),
        click.option(
            "--format",
            "output_format",
            type=click.Choice(["mp4", "h265", "prores"]),
            default=None,
            help="Output format override (default: config value)",
        ),
        click.option(
            "--quality",
            "-q",
            type=click.Choice(["high", "medium", "low"]),
            default=None,
            help="Output quality: high, medium (balanced), low (fast); default: from config",
        ),
        click.option(
            "--output",
            "-o",
            "-O",
            type=click.Path(),
            callback=output_path,
            help=(
                "Output file path. The run writes it inside its own directory and "
                "adds a recipe hash to the name; each rerun gets a new run directory"
            ),
        ),
        click.option(
            "--music",
            "-m",
            type=str,
            default=None,
            help=(
                "Music: path to audio file, 'auto' to choose as configured, 'recordings' to play "
                "the music recorded in the videos all through (one song if there is too little of it), "
                "'song' for one song, or omit for default behavior"
            ),
        ),
        click.option(
            "--no-music",
            "no_music",
            is_flag=True,
            default=False,
            help="Disable all music (skip both provided files and AI generation)",
        ),
        click.option(
            "--original-audio/--no-original-audio",
            default=True,
            help="Keep recordings from videos and Live Photos (default: on); off leaves only music",
        ),
    ]
    return _apply(command, options)


def run_options(command: FC) -> FC:
    """How far the run goes, where the result lands, and what is written over the clips."""
    options = [
        click.option(
            "--dry-run",
            is_flag=True,
            help="Discover inputs and show preparation needs without selection or generation",
        ),
        click.option(
            "--no-render",
            is_flag=True,
            help=(
                "Run story-first selection and its audience and media checks, then stop "
                "before encoding. Unlike --dry-run, this picks the clips it would actually ship"
            ),
        ),
        click.option(
            "--trace-selection",
            type=click.Path(dir_okay=False, path_type=Path),
            help="Write a stage-by-stage report of how the clips were chosen",
        ),
        click.option(
            "--include",
            "include_asset",
            metavar="ASSET_ID",
            multiple=True,
            help="Keep this picture in the cut even if the editor would drop it (repeatable)",
        ),
        click.option(
            "--exclude",
            "exclude_asset",
            metavar="ASSET_ID",
            multiple=True,
            help="Leave this picture out of the cut (repeatable)",
        ),
        click.option(
            "--sharing",
            type=click.Choice(["just-us", "family", "shareable"]),
            default=None,
            help="Who the film is for: just-us (the household), family (default: "
            "defaults.sharing) or shareable (anyone)",
        ),
        click.option(
            "--upload-to-immich/--no-upload-to-immich",
            default=None,
            help="Upload the film to Immich, or keep it local for this run "
            "(default: upload.enabled)",
        ),
        click.option(
            "--album", type=str, default=None, help="Immich album name for uploaded video"
        ),
        click.option(
            "--create-album",
            is_flag=True,
            default=False,
            help="Make an Immich album of the cut's pictures, with or without --no-render; "
            "an uploaded film goes in next to them",
        ),
        click.option("--photos-only", is_flag=True, default=False, help=PHOTOS_ONLY_HELP),
        click.option(
            "--add-date/--no-add-date",
            default=None,
            help="Caption each clip with its date (default: defaults.add_date, on)",
        ),
        click.option(
            "--add-place/--no-add-place",
            default=None,
            help="Caption each clip with its place (default: defaults.add_place, on)",
        ),
        click.option(
            "--keep-intermediates",
            is_flag=True,
            default=False,
            help="Keep intermediate files for debugging",
        ),
        click.option(
            "--privacy-mode",
            is_flag=True,
            default=False,
            help="Demo mode: blur every clip frame, scramble the audio, fake the person names",
        ),
        click.option(
            "--title",
            "title_override",
            type=str,
            default=None,
            help="Override video title text",
        ),
        click.option(
            "--llm-title/--no-llm-title",
            default=None,
            help=(
                "Experimental, off by default (title_screens.llm_titles): --llm-title lets "
                "the configured reader name a special day or a trip and write the film's "
                "summary for this run; --no-llm-title keeps the app's own title and no "
                "summary. Period, people, birthday, holiday and on-this-day films always get "
                "the app's title, an album film its album's name (--title still wins)"
            ),
        ),
        click.option(
            "--subtitle",
            "subtitle_override",
            type=str,
            default=None,
            help="Override video subtitle text",
        ),
    ]
    return _apply(command, options)


def selection_options(command: FC) -> FC:
    """What the candidate pool may hold."""
    options = [
        click.option(
            "--themes/--no-themes",
            "themes",
            default=None,
            help=(
                "Let this film stop now and then at a subject its pictures keep coming back to, "
                "or run by date from end to end (default: effects.themes). Needs effects.enabled"
            ),
        ),
        click.option(
            "--include-live-photos/--no-live-photos",
            "include_live_photos",
            default=None,
            help="Include Live Photo clips: one plays as motion when its clip (merged when burst-captured) lasts at least 2.5 s and moves",
        ),
        click.option(
            "--include-photos/--no-photos",
            "include_photos",
            default=None,
            help="Include photos as animated Ken Burns clips (blur background, face-aware pan)",
        ),
        click.option(
            "--allow-unfinished-period",
            is_flag=True,
            default=False,
            help=(
                "Make this one film of a period that is not over yet (this year, this "
                "month, an --end still ahead); it ends today. Without it such a film is "
                "refused until 3 days after the period ends. Never set by automation"
            ),
        ),
        click.option(
            "--accept-any-provenance",
            is_flag=True,
            default=False,
            help=(
                "Keep forwarded and re-encoded media for this memory; date, person, "
                "privacy, and Live Photo boundaries still apply"
            ),
        ),
        click.option(
            "--photo-duration",
            type=float,
            default=None,
            help="Duration per photo clip in seconds (default: 4.0)",
        ),
    ]
    return _apply(command, options)


def per_memory_type_options(command: FC) -> FC:
    """Flags that mean something for one --memory-type only: trip picking, and how far back."""
    options = [
        click.option(
            "--trip-index",
            type=int,
            default=None,
            help="Select a specific trip by index (use with --memory-type trip)",
        ),
        click.option(
            "--all-trips",
            is_flag=True,
            default=False,
            help="Generate a video for every detected trip (use with --memory-type trip)",
        ),
        click.option(
            "--years-back",
            type=int,
            default=None,
            help=(
                "Years before the film's year to look back for on_this_day or holiday; "
                "with --birthday, makes the birthdays film: each birthday ±1 day, not the year"
            ),
        ),
        click.option(
            "--near-date",
            type=str,
            default=None,
            help="Select trip closest to this date (YYYY-MM-DD, use with --memory-type trip)",
        ),
        click.option(
            "--event-id",
            type=str,
            default=None,
            help="Exact catalogue event ID (use with --memory-type special_day and --day)",
        ),
        click.option(
            "--day",
            type=click.DateTime(formats=["%Y-%m-%d"]),
            callback=calendar_day,
            default=None,
            help=(
                "The day this memory is about (YYYY-MM-DD). With --memory-type "
                "special_day it names a catalogued day, whose title comes from the "
                "catalogue rather than from here (`immich-memories days-due` lists "
                "them). With --memory-type on_this_day it is the anniversary to look "
                "back from, so the cut is reproducible; without it, today"
            ),
        ),
    ]
    return _apply(command, options)


def automation_options(command: FC) -> FC:
    """The identity a scheduled or auto run carries so its attempt can be recorded."""
    options = [
        click.option(
            "--source",
            type=click.Choice(["manual", "scheduled", "auto"]),
            default="manual",
            hidden=True,
        ),
        click.option("--memory-key", type=str, default=None, hidden=True),
        click.option("--memory-category", type=str, default=None, hidden=True),
        click.option("--automation-attempt-id", type=str, default=None, hidden=True),
        decline_thin_option,
    ]
    return _apply(command, options)
