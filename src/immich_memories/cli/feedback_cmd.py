"""`feedback`: say what was wrong, or nice, in a film you watched. Kept on the run, sent nowhere."""

from __future__ import annotations

from itertools import chain

import click

from immich_memories.db import Store, open_store
from immich_memories.operations.feedback_marks import (
    MISSING,
    PICTURE,
    REASONS,
    WHATS,
    clock,
    mark_film,
    read_marks,
    remove_mark,
)
from immich_memories.operations.feedback_text import feedback_text
from immich_memories.operations.film_parts import FilmView, film_view


def _latest_film(store: Store) -> str:
    """The newest run that made a film: a preparation or a failed run has nothing to watch."""
    from immich_memories.tracking.run_database import RunDatabase

    runs = RunDatabase(store).list_runs(limit=100, status="completed", with_events=False)
    run_id = next((run.run_id for run in runs if run.output_path), None)
    if run_id is None:
        raise LookupError("No film yet. Make one with `immich-memories generate`.")
    return run_id


def _shot_list(film: FilmView) -> str:
    """The shots by number, so that one can be named: when each plays, and what it is."""
    if not film.shots:
        return "This run kept no shots. Its music and title can still be marked.\n"
    lines = [
        f"{shot.number:>4}  {clock(shot.start):>6}  {'video' if shot.motion else 'photo'}"
        for shot in film.shots
    ]
    return "\n".join(["Shot    Time", *lines, ""])


def _reasons_help() -> str:
    rest = next(reasons for what, reasons in REASONS.items() if what not in (PICTURE, MISSING))
    return f"Why. A picture: {', '.join(REASONS[PICTURE])}. Anything else: {', '.join(rest)}"


def register_feedback_command(main: click.Group) -> None:
    """Add the command that keeps marks on a film."""

    @main.command("feedback")
    @click.argument("run_id", required=False)
    @click.option("--at", metavar="SHOT|TIME", help="A shot's number (7) or a film time (1:23)")
    @click.option(
        "--what",
        type=click.Choice(WHATS),
        default=PICTURE,
        show_default=True,
        help="What the mark is about; `missing` is something the film should have shown",
    )
    # A choice, so that a reason typed in somebody's own words is refused before it is kept.
    @click.option(
        "--because",
        metavar="REASON",
        type=click.Choice(sorted(set(chain.from_iterable(REASONS.values())))),
        help=_reasons_help(),
    )
    @click.option("--note", default="", help="In your own words; stays here unless you include it")
    @click.option("--undo", type=int, metavar="N", help="Take back mark N")
    @click.pass_context
    def feedback(
        ctx: click.Context,
        run_id: str | None,
        at: str | None,
        what: str,
        because: str | None,
        note: str,
        undo: int | None,
    ) -> None:
        """Mark what was wrong, or nice, in a film. Defaults to the latest film.

        Without options it lists the film's shots and your marks. `report --feedback` prints
        the marks as a text to share: no pictures, names, places or dates. Nothing is sent.
        """
        store = open_store(ctx.obj["config"])
        try:
            film_id = run_id or _latest_film(store)
            if undo is not None:
                remove_mark(store, film_id, undo)
            elif at or because or note or what != PICTURE:
                mark_film(store, film_id, what=what, because=because, at=at, note=note)
            film = film_view(store, film_id)
        except (LookupError, ValueError) as error:
            raise click.ClickException(str(error)) from error
        marks = read_marks(store, film_id)
        if marks:
            click.echo(feedback_text(film, marks, include_notes=True), nl=False)
            click.echo("\nShare it: immich-memories report --feedback " + film_id)
        else:
            click.echo(_shot_list(film), nl=False)
