"""Stable, plain-text summary for read-only generation planning."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import click

from immich_memories.music_choice import is_file, plays_recordings
from immich_memories.processing.output_canvas import OutputCanvas
from immich_memories.processing.timeline_budget import TimelinePlan


@dataclass(frozen=True, slots=True)
class GenerationPreview:
    """Resolved generation decisions available before rendering begins."""

    memory_type: str
    date_range: str
    video_candidates: int
    live_photo_candidates: int
    photo_candidates: int
    selected_videos: int
    selected_photos: int
    selected_duration: float
    timeline: TimelinePlan
    canvas: OutputCanvas
    output_path: Path
    upload_intent: bool
    music_policy: str
    title: str = ""
    subtitle: str | None = None
    sharing: str = "family"
    # A --no-render plan keeps a cut, not a film: `runs render` makes a new run, so the
    # folder it lands in cannot be named yet.
    film_pending: bool = False
    settled_seconds: float | None = None

    @property
    def selected_total(self) -> int:
        return self.selected_videos + self.selected_photos

    @property
    def title_card_count(self) -> int:
        opening = int(self.timeline.title_duration > 0.0)
        ending = int(self.timeline.ending_duration > 0.0)
        return opening + self.timeline.max_dividers + ending

    @property
    def estimated_final_duration(self) -> float:
        if self.settled_seconds is not None:
            return self.settled_seconds
        return (
            min(self.selected_duration, self.timeline.content_budget)
            + self.timeline.title_budget
            - self.timeline.transition_budget
        )

    @property
    def month_divider_summary(self) -> str | None:
        if self.timeline.divider_policy == "all":
            if self.timeline.eligible_dividers == 0:
                return "none needed (one selected month)"
            return f"all {self.timeline.eligible_dividers} selected month changes"
        if self.timeline.divider_policy == "none":
            return (
                "none (complete set would exceed "
                f"{self.timeline.soft_max_duration:.1f}s soft maximum)"
            )
        return None


def music_policy(*, config, music: str | None, no_music: bool) -> str:
    """Describe music intent without generating or inspecting media."""
    if no_music:
        return "disabled"
    if plays_recordings(music, config.audio.soundtrack):
        return "the music recorded in its videos"
    if is_file(music):
        return "provided file"
    from immich_memories.generate_music import music_config_available, own_music_available

    if music_config_available(config):
        from immich_memories.generate_music import ace_step_bundled_reason

        if reason := ace_step_bundled_reason(config):
            return f"bundled track ({reason})"
        return "automatic"
    if own_music_available(config):
        return "your music folder (bundled tracks for moods it lacks)"
    return "bundled track"


def planned_output_line(path: Path) -> str:
    """The path as the run will write it, with the parts only selection can fill in.

    A recipe hash joins the name once the clips are chosen, and every run gets its own
    folder named after that name and the run id (#1989). A path that already carries its
    hash (a --no-render plan, after selection) keeps it and gains no placeholder (#2155).
    """
    from immich_memories.filename_builder import carries_recipe_hash

    name = path.stem if carries_recipe_hash(path) else f"{path.stem}_<recipe>"
    return f"Output (planned): {path.parent}/{name}_<run id>/{name}{path.suffix}"


def print_generation_preview(preview: GenerationPreview) -> None:
    """Print a stable summary even when interactive progress is disabled."""
    click.echo("Selection plan (no video will be created)")
    click.echo(f"Memory: {preview.memory_type}")
    click.echo(f"Date range: {preview.date_range}")
    click.echo(
        "Candidates: "
        f"{preview.video_candidates} video, "
        f"{preview.photo_candidates} photo "
        f"({preview.live_photo_candidates} of them Live Photos)"
    )
    click.echo(
        f"Selected: {preview.selected_total} "
        f"({preview.selected_videos} video, {preview.selected_photos} photo)"
    )
    click.echo(f"Estimated content duration: {preview.selected_duration:.1f}s")
    if preview.month_divider_summary is not None:
        click.echo(f"Month dividers: {preview.month_divider_summary}")
    click.echo(f"Title cards: {preview.title_card_count} ({preview.timeline.title_budget:.1f}s)")
    click.echo(f"Estimated final duration: {preview.estimated_final_duration:.1f}s")
    click.echo(
        f"Canvas: {preview.canvas.width}x{preview.canvas.height} ({preview.canvas.orientation})"
    )
    click.echo(f"Title: {preview.title}")
    if preview.subtitle:
        click.echo(f"Subtitle: {preview.subtitle}")
    click.echo(f"Sharing: {preview.sharing}")
    click.echo(f"Music: {preview.music_policy}")
    if preview.film_pending:
        click.echo(
            f"Film: not rendered yet. `runs render` writes it under {preview.output_path.parent}"
        )
    else:
        click.echo(planned_output_line(preview.output_path))
    click.echo(f"Upload: {'planned' if preview.upload_intent else 'disabled'}")


def print_cut_ending(attempt_dir: Path | None, run_id: str | None) -> None:
    """End the plan the way a rendered run ends: the CHECK line, then the cut in order."""
    from immich_memories.analysis.audience.review_list import review_count
    from immich_memories.cli._run_summary import render_cut_ending
    from immich_memories.operations.storyboard import read_storyboard

    click.echo(
        render_cut_ending(
            storyboard=read_storyboard(attempt_dir) if attempt_dir else None,
            run_id=run_id,
            review_before_sharing=review_count(attempt_dir),
        )
    )


def print_dry_run_preparation(
    *,
    context,
    assets,
    photos,
    output_canvas,
    output_path,
    config,
    music,
    no_music,
    should_upload,
    album_name,
    canvas_provisional=False,
) -> tuple[Path, bool, str | None]:
    """Describe discovered inputs and the preparation they still owe, without selecting."""
    from immich_memories.analysis.preparation.scope import unprepared_pictures
    from immich_memories.db import open_store

    click.echo("Dry-run preparation (selection was not run; no video will be created)")
    click.echo(f"Memory: {context.product}")
    click.echo(f"Date range: {context.label}")
    click.echo(f"Candidates: {len(assets)} video, {len(photos)} photo")
    click.echo(f"Target duration: {context.target_seconds:.1f}s")
    click.echo(
        f"Preparation: {unprepared_pictures(config, open_store(config), (*assets, *photos)).line()}"
    )
    click.echo("Selection: pending (use --no-render to run story-first selection)")
    click.echo(
        f"Canvas: {output_canvas.width}x{output_canvas.height} ({output_canvas.orientation})"
        + (" — provisional until selection" if canvas_provisional else "")
    )
    click.echo(f"Sharing: {config.defaults.sharing}")
    click.echo(f"Music: {music_policy(config=config, music=music, no_music=no_music)}")
    click.echo(planned_output_line(output_path))
    click.echo(f"Upload: {'planned' if should_upload else 'disabled'}")
    return output_path, should_upload, album_name
