"""The `survey` command, and the question asked at the start of an ordinary command."""

from __future__ import annotations

import os
import sys
import webbrowser
from collections.abc import Mapping
from typing import TYPE_CHECKING

import click
from sqlalchemy.exc import SQLAlchemyError

from immich_memories import survey

if TYPE_CHECKING:
    from immich_memories.config.loader import Config

_ASK = (
    "A small favour? Immich Memories has no telemetry, on purpose, so I can't see how you\n"
    "use it or where it gets in your way. Would you take a 3-minute anonymous survey? No\n"
    "email, no name, your IP isn't stored, and you see exactly what gets sent before\n"
    "sending it."
)


def _invitation(link: str) -> str:
    return (
        f"{_ASK}\n"
        f"Take it: {link}\n"
        "Not now: it'll ask again after the next update. "
        "Never: immich-memories survey --never"
    )


# Commands that are never an invitation point: the survey's own, the UI (it has a banner) and
# the automation group (`auto run` is what the scheduler launches).
_SKIPPED_COMMANDS = frozenset({"survey", "ui", "auto"})
# Flags that mean a script or a scheduler is reading the output.
_MACHINE_FLAGS = frozenset({"--json", "--quiet", "--automation-attempt-id"})
_AUTOMATED_SOURCES = frozenset({"auto", "scheduled"})
_CHOICES = {"y": "taken", "l": "later", "n": "never"}


def _is_automated(args: tuple[str, ...], env: Mapping[str, str]) -> bool:
    """Whether this run is a machine's: CI, machine-readable output, or an automation run."""
    if env.get("CI", "").strip().lower() not in {"", "0", "false", "no", "off"}:
        return True
    for index, arg in enumerate(args):
        flag, _, value = arg.partition("=")
        if flag in _MACHINE_FLAGS:
            return True
        if flag == "--source":
            chosen = value or (args[index + 1] if index + 1 < len(args) else "")
            if chosen in _AUTOMATED_SOURCES:
                return True
    return False


def _asks_here(ctx: click.Context) -> bool:
    """Only a person at a terminal, running an ordinary command, is asked."""
    command = ctx.invoked_subcommand
    if command is None or command in _SKIPPED_COMMANDS or ctx.resilient_parsing:
        return False
    if ctx.meta.get("help_requested"):
        return False
    if _is_automated(tuple(ctx.meta.get("raw_args", ())), os.environ):
        return False
    return sys.stdin.isatty() and sys.stdout.isatty()


def _ask(config: Config) -> None:
    click.echo()
    click.echo(_ASK)
    try:
        answer = click.prompt(
            "[y] yes, open it   [l] later (asks again after the next update)   [n] never ask again",
            type=click.Choice(list(_CHOICES), case_sensitive=False),
            default="l",
            show_choices=False,
            show_default=False,
            prompt_suffix=": ",
        )
    except click.Abort:  # Ctrl-C or end of input: not now, and the command carries on
        click.echo()
        answer = "l"
    choice = _CHOICES[answer.lower()]
    if choice == "taken":
        link = survey.survey_link("cli", config)
        click.echo(f"Opening {link}")
        webbrowser.open(link)
    survey.record_choice(config, choice)  # type: ignore[arg-type]
    click.echo()


def invite_at_start(ctx: click.Context, config: Config) -> None:
    """Ask once per version, before the command runs. The survey never fails or blocks a run."""
    if not _asks_here(ctx):
        return
    try:
        if survey.should_show(survey.load_state(config)):
            _ask(config)
    except (SQLAlchemyError, OSError, ValueError):
        return


def _status_line(state: survey.SurveyState) -> str:
    if (name := survey.opted_out_by()) is not None:
        return f"Off: {name} is set, so nothing is ever shown."
    if state.dismissed_forever:
        return "You chose never: it will never ask again."
    answer = state.seen.get(survey.SURVEY_ID)
    if answer == "taken":
        return f"Survey {survey.SURVEY_ID}: taken. It won't ask again for this survey."
    if answer == "later":
        return (
            f"Survey {survey.SURVEY_ID}: postponed; it asks again after the next update "
            f"(postponed on {state.later_version})."
        )
    return f"Survey {survey.SURVEY_ID}: not asked yet."


def register_survey_command(main: click.Group) -> None:
    """Add `survey`: the link and the explanation, and the switch to stop being asked."""

    @main.command("survey")
    @click.option("--open", "open_it", is_flag=True, help="Open the survey in your browser")
    @click.option("--never", is_flag=True, help="Never invite me to a survey again")
    @click.option("--status", is_flag=True, help="Say what this install did with the invitation")
    @click.pass_context
    def survey_command(ctx: click.Context, open_it: bool, never: bool, status: bool) -> None:
        """The anonymous user survey: its link, and how to stop being invited.

        Nothing is sent from here. The link is printed, and opened only with --open.
        """
        config: Config = ctx.obj["config"]
        if never:
            survey.record_choice(config, "never")
            click.echo("Done. It won't ask again.")
            return
        if status:
            click.echo(_status_line(survey.load_state(config)))
            return
        link = survey.survey_link("cli", config)
        click.echo(_invitation(link))
        if open_it:
            webbrowser.open(link)
            survey.record_choice(config, "taken")
