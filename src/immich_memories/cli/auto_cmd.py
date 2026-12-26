"""Automation CLI commands -- suggest, run, install, and history."""

from __future__ import annotations

import json as json_mod
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any

import click
from rich.table import Table

from immich_memories.automation.candidates import DEFAULT_SUGGESTION_LIMIT
from immich_memories.automation.failure_backoff import backoff_label
from immich_memories.automation.models import AutoOutcome, AutoRunResult
from immich_memories.cli._helpers import console, print_error, print_info, print_success
from immich_memories.cli.lost_shots import print_lost_shots
from immich_memories.config.loader import Config
from immich_memories.db import open_store
from immich_memories.memory_types.factory import list_memory_types
from immich_memories.operational_warnings import render_warnings

if TYPE_CHECKING:
    from immich_memories.automation.system_scheduler import SchedulerInstallResult

logger = logging.getLogger(__name__)


def _date_label(c: Any) -> str:
    """The window a candidate covers; an on-this-day film draws on past years, not today."""
    years = c.extra_params.get("source_years")
    if years:
        return f"{c.date_range_start:%m-%d} in {years[0]} to {years[-1]}"
    return f"{c.date_range_start} to {c.date_range_end}"


def _print_candidates_table(candidates: list) -> None:
    table = Table(title="Memory Candidates")
    table.add_column("#", style="dim", justify="right")
    table.add_column("Type", style="cyan", min_width=18, no_wrap=True)
    table.add_column("Date Range", style="green")
    table.add_column("Score", justify="right")
    table.add_column("Reason")
    table.add_column("Assets", justify="right")

    names = {item["type"]: item["name"] for item in list_memory_types()}
    names.update(album="Album", person_monthly="Person month", monthly_backfill="Missed month")
    for i, c in enumerate(candidates, 1):
        label = names.get(c.memory_type, "Memory")
        if c.person_names:
            label += f"\n({', '.join(c.person_names)})"
        reason = c.reason
        source = c.extra_params.get("source")
        if source:
            # A proposal that came from something other than the calendar has
            # to say so, or its arrival reads as a coincidence.
            reason += f"\nvia {source}"
        table.add_row(
            str(i),
            label,
            _date_label(c),
            f"{c.score:.3f}",
            reason,
            str(c.asset_count),
        )

    console.print(table)


def _candidates_to_json(candidates: list) -> str:
    rows = [
        {
            "memory_type": c.memory_type,
            "category": c.category.value,
            "date_range": f"{c.date_range_start} to {c.date_range_end}",
            "score": round(c.score, 3),
            "reason": c.reason,
            "asset_count": c.asset_count,
            "person_names": c.person_names,
            "memory_key": c.memory_key,
            # Always present, so a consumer never has to tell "the calendar
            # proposed this" from "field missing".
            "source": c.extra_params.get("source"),
            "source_years": c.extra_params.get("source_years"),
        }
        for c in candidates
    ]
    return json_mod.dumps(rows, indent=2)


def _auto_result_to_json(result: AutoRunResult, runtime: dict[str, Any]) -> str:
    """Serialize the stable machine-facing automation result contract."""
    return json_mod.dumps(
        {
            "runtime": runtime,
            "outcome": result.outcome.value,
            "action": result.action.value if result.action is not None else None,
            "reason": result.reason,
            "candidate_key": result.candidate.memory_key if result.candidate else None,
            "category": result.candidate.category.value if result.candidate else None,
            "run_id": result.run_id,
            # Always present, so a consumer never has to tell "no error"
            # from "field missing".
            "error": result.error,
            "output_path": str(result.output_path) if result.output_path else None,
            "recent_categories": list(result.recent_categories),
            "rejections": [
                {
                    "category": rejection.category,
                    "memory_key": rejection.memory_key,
                    "rule": rejection.rule,
                }
                for rejection in result.rejections
            ],
            "passed_over": [
                {"category": tried.category, "memory_key": tried.memory_key, "reason": tried.reason}
                for tried in result.passed_over
            ],
            "library_fill": result.library_fill.to_dict() if result.library_fill else None,
            "lost_shots": render_warnings(list(result.lost_shots)),
        }
    )


def _print_auto_run_result(result: AutoRunResult) -> None:
    """Render one auto run for a human; failures are reported by the caller on stderr."""
    if result.outcome is AutoOutcome.COMPLETED:
        print_success(f"{result.outcome.value}: {result.reason} ({result.output_path})")
    elif result.outcome is not AutoOutcome.FAILED:
        print_info(f"{result.outcome.value}: {result.reason}")

    print_lost_shots(result.lost_shots)
    for tried in result.passed_over:
        print_info(f"Passed over {tried.category} ({tried.memory_key}): {tried.reason}")
    if result.candidate is not None:
        print_info(f"Candidate: {result.candidate.category.value} ({result.candidate.memory_key})")
    if result.recent_categories:
        print_info(f"Recent auto categories: {', '.join(result.recent_categories)}")
    for rejection in result.rejections:
        print_info(f"Rejected {rejection.category} ({rejection.memory_key}): {rejection.rule}")
    if result.library_fill is not None:
        print_info(result.library_fill.line())


def _print_pending_delivery_status(payload: dict[str, Any]) -> None:
    """Render durable queue size separately from artifact retryability."""
    pending_count = payload["pending_delivery_count"]
    oldest_pending = payload["oldest_pending_delivery"]
    if oldest_pending:
        noun = "item" if pending_count == 1 else "items"
        print_info(
            f"Pending delivery queue: {pending_count} {noun}; "
            f"oldest retryable run {oldest_pending['run_id']}"
        )
    elif pending_count:
        noun = "item" if pending_count == 1 else "items"
        print_info(f"Pending delivery queue: {pending_count} {noun}; no retryable artifact exists")
    else:
        print_info("Pending delivery queue: empty")


def _print_notification_status(payload: dict[str, Any]) -> None:
    """Render optional delivery health without exposing configured provider URLs."""
    health = payload["notification_health"]
    if health and health["cooldown_active"]:
        print_info(
            "Notification delivery: paused "
            f"({health['failure_category']}, until {health['cooldown_until']})"
        )
    elif health and health["last_success_at"]:
        print_info(f"Notification delivery: ready (last success {health['last_success_at']})")
    else:
        print_info("Notification delivery: no successful delivery recorded")


def _print_history_table(runs: list) -> None:
    table = Table(title="Auto-Generated Memories")
    table.add_column("Date", style="green")
    table.add_column("Type", style="cyan")
    table.add_column("Date Range")
    table.add_column("Output")

    for run in runs:
        date_range = ""
        if run.date_range_start and run.date_range_end:
            date_range = f"{run.date_range_start} to {run.date_range_end}"
        output = Path(run.output_path).name if run.output_path else "-"
        table.add_row(
            run.created_at.strftime("%Y-%m-%d %H:%M"),
            run.memory_type or "-",
            date_range,
            output,
        )

    console.print(table)


@click.group()
def auto() -> None:
    """Automation -- detect and generate memory candidates."""


@auto.command()
@click.option("--json", "as_json", is_flag=True, help="Machine-readable output")
@click.option("--limit", default=DEFAULT_SUGGESTION_LIMIT, help="Max candidates to show")
@click.option("--type", "memory_type", default=None, help="Filter by memory type")
@click.pass_context
def suggest(ctx: click.Context, as_json: bool, limit: int, memory_type: str | None) -> None:
    """Show prioritized memory candidates."""
    from immich_memories.automation.runner import AutoRunner
    from immich_memories.automation.status import SuggestOutcome

    config: Config = ctx.obj["config"]
    runner = AutoRunner(config, config_path=ctx.obj["config_path"])
    candidates = runner.suggest(limit=limit)

    if runner.last_suggest_status.outcome is SuggestOutcome.PREFLIGHT_FAILED:
        error = runner.last_suggest_status.error or "Immich preflight failed"
        if as_json:
            click.echo(json_mod.dumps({"error": error}))
        else:
            click.echo(error, err=True)
        ctx.exit(1)

    if not as_json:
        for key, reason in sorted(runner.last_backoff_skips.items()):
            print_info(f"Backing off {backoff_label(key)} ({reason})")
        for note in runner.last_notes:
            print_info(note)

    if memory_type:
        candidates = [c for c in candidates if c.memory_type == memory_type]

    if not candidates:
        click.echo("[]") if as_json else print_info("No candidates found")
        return

    click.echo(_candidates_to_json(candidates)) if as_json else _print_candidates_table(candidates)


@auto.command("run")
@click.option("--candidate", "candidate_key", help="Exact memory_key from auto suggest --json")
@click.option("--dry-run", is_flag=True, help="Show what would be generated")
@click.option("--force", is_flag=True, help="Skip cooldown check")
@click.option("--cooldown", type=int, default=None, help="Min hours since last auto-run")
@click.option("--upload", is_flag=True, help="Upload to Immich")
@click.option(
    "--quiet",
    is_flag=True,
    help="One machine-readable line per decision, no progress display; -v adds log detail",
)
@click.pass_context
def run_cmd(
    ctx: click.Context,
    dry_run: bool,
    force: bool,
    cooldown: int | None,
    upload: bool,
    quiet: bool,
    candidate_key: str | None,
) -> None:
    """Generate the chosen eligible candidate, or the highest-scoring one."""
    from immich_memories.automation import runtime_provenance as provenance_module
    from immich_memories.automation.runner import AutoRunner

    config: Config = ctx.obj["config"]
    provenance = provenance_module.runtime_provenance()
    previous_logging_disable = logging.root.manager.disable
    if quiet:
        logging.disable(logging.CRITICAL)
    try:
        logger.info("auto run starting — %s", provenance.describe())
        if provenance.is_stale:
            # WHY: --quiet turns logging off entirely, and a scheduled job is exactly
            # where nobody is watching. Staleness must reach the error log by itself.
            click.echo(f"warning: scheduled code is stale — {provenance.describe()}", err=True)
        result = AutoRunner(config, config_path=ctx.obj["config_path"]).run_one(
            force=force,
            cooldown_hours=cooldown,
            upload=upload,
            dry_run=dry_run,
            candidate_key=candidate_key,
        )
    finally:
        if quiet:
            logging.disable(previous_logging_disable)

    if quiet:
        click.echo(_auto_result_to_json(result, provenance.to_dict()))
    else:
        _print_auto_run_result(result)

    if result.outcome is AutoOutcome.FAILED:
        detail = f": {result.error}" if result.error and result.error != result.reason else ""
        click.echo(f"{result.outcome.value}: {result.reason}{detail}", err=True)
        ctx.exit(1)


@auto.command()
@click.option("--limit", default=10, help="Number of entries to show")
@click.pass_context
def history(ctx: click.Context, limit: int) -> None:
    """Show recent auto-generated memories."""
    from immich_memories.tracking.run_database import RunDatabase

    config: Config = ctx.obj["config"]
    db = RunDatabase(open_store(config))
    auto_runs = db.list_runs(limit=limit, status="completed", source="auto")

    if not auto_runs:
        print_info("No auto-generated memories found")
        return

    _print_history_table(auto_runs)


@auto.command()
@click.option("--json", "as_json", is_flag=True, help="Machine-readable output")
@click.pass_context
def status(ctx: click.Context, as_json: bool) -> None:
    """Show durable automation and external scheduler state."""
    from immich_memories.automation import runtime_provenance as provenance_module
    from immich_memories.automation.runner import AutoRunner
    from immich_memories.automation.system_scheduler import get_scheduler_status

    config: Config = ctx.obj["config"]
    provenance = provenance_module.runtime_provenance()
    runner = AutoRunner(config, config_path=ctx.obj["config_path"])
    # Asking on purpose is a writer's act: an attempt a dead process left is ended here,
    # with its one failure notice, as the next run or the timer would.
    runner.settle_interrupted_attempts()
    payload = runner.status(refresh_suggestion=True).to_dict()
    scheduler = get_scheduler_status()
    scheduler_state = (
        "unknown" if scheduler.active is None else "active" if scheduler.active else "inactive"
    )
    from immich_memories.automation.last_trigger import read_last_trigger
    from immich_memories.automation.scheduler_in_use import describe_scheduler

    in_use = describe_scheduler(config, scheduler, read_last_trigger(config))
    payload["scheduler"] = {
        "in_use": in_use.in_use,
        "summary": in_use.summary,
        "platform": scheduler.platform,
        "installed": scheduler.installed,
        "active": scheduler.active,
        "state": scheduler_state,
        "paths": [str(path) for path in scheduler.paths],
    }
    payload["runtime"] = provenance.to_dict()
    from immich_memories.automation.local_network_check import interpreter_note
    from immich_memories.config.loader import config_state_dir

    interpreter_changed = interpreter_note(config_state_dir(ctx.obj["config_path"]))
    payload["local_network"] = {"interpreter_changed": interpreter_changed}

    if as_json:
        click.echo(json_mod.dumps(payload))
        return

    last_attempt = payload["last_attempt"]
    last_run = payload["last_completed_auto_run"]
    cooldown_status = payload["cooldown"]
    print_info(f"Scheduler: {in_use.summary}")
    if interpreter_changed:
        print_error(interpreter_changed)
    if provenance.is_stale:
        print_error(f"Running code: {provenance.describe()}")
    else:
        print_info(f"Running code: {provenance.describe()}")
    print_info(
        "Last attempt: "
        + (
            f"{last_attempt['outcome']} — {last_attempt['reason']}"
            + (f" (phase: {last_attempt['last_phase']})" if last_attempt["last_phase"] else "")
            if last_attempt
            else "none"
        )
    )
    print_info(
        "Last completed auto run: "
        + (f"{last_run['run_id']} ({last_run['category'] or '-'})" if last_run else "none")
    )
    _print_last_run_model_spend(config, last_run)
    print_info(
        f"Cooldown: {'active' if cooldown_status['active'] else 'ready'} "
        f"({cooldown_status['hours']}h)"
    )
    categories = payload["recent_categories"]
    print_info(f"Recent categories: {', '.join(categories) if categories else 'none'}")
    rejections = payload["rejection_reasons"]
    print_info(f"Current rejection rules: {', '.join(rejections) if rejections else 'none'}")
    for tried in payload["passed_over"]:
        print_info(f"Passed over {backoff_label(tried['memory_key'])}: {tried['reason']}")
    suggestion = payload["suggestion"]
    if suggestion["outcome"] in {"preflight_failed", "discovery_failed"}:
        print_info(f"Suggestion snapshot unavailable: {suggestion['error']}")
    _print_notification_status(payload)
    _print_pending_delivery_status(payload)
    if fill := payload["library_fill"]:
        from immich_memories.automation.library_fill import FillReport

        report = FillReport.from_dict(fill)
        print_info(f"{report.line()}, last run {report.finished_at.astimezone():%Y-%m-%d %H:%M}")


def _check_local_network(config: Config, config_path: Path | None, *, shim: Path) -> None:
    """On macOS, ask launchd whether a scheduled job can reach a LAN Immich (#2242)."""
    import os

    from immich_memories.automation import local_network_check as check
    from immich_memories.config.loader import config_state_dir

    if not check.immich_is_on_the_local_network(config.immich.url):
        return
    state_dir = config_state_dir(config_path)
    if changed := check.interpreter_note(state_dir):
        print_info(f"  {changed}")
    print_info("  Checking through launchd that a scheduled job can reach Immich...")
    outcome = check.run_check(
        shim=shim, config_path=config_path, state_dir=state_dir, uid=os.getuid()
    )
    check.record_check(state_dir, outcome)
    if outcome.passed:
        print_success("Scheduled runs can reach Immich on your local network.")
    else:
        print_error(outcome.advice.replace(outcome.interpreter, "this interpreter"))
        print_info("Scheduled interpreter:")
        click.echo(outcome.interpreter)


@auto.command()
@click.option("--hour", default=9, type=click.IntRange(0, 23), help="Hour to run (0-23)")
@click.option("--minute", default=0, type=click.IntRange(0, 59), help="Minute to run (0-59)")
@click.option(
    "--cooldown",
    type=int,
    default=None,
    help="Cooldown hours between runs; default: automation.cooldown_hours at each run",
)
@click.option("--uninstall", is_flag=True, help="Remove installed scheduler")
@click.option("--show", is_flag=True, help="Show config without installing")
@click.option(
    "--force",
    is_flag=True,
    help="Schedule this install even when its checkout is a worktree or behind its upstream",
)
@click.pass_context
def install(
    ctx: click.Context,
    hour: int,
    minute: int,
    cooldown: int | None,
    uninstall: bool,
    show: bool,
    force: bool,
) -> None:
    """Install system-level scheduler (launchd/systemd/cron)."""
    from immich_memories.automation.system_scheduler import (
        StaleScheduledCodeError,
        install_scheduler,
        show_scheduler_config,
        uninstall_scheduler,
    )

    config_path: Path | None = ctx.obj["config_path"]

    if show:
        content = show_scheduler_config(hour, minute, cooldown, config_path=config_path)
        if content:
            click.echo(content)
        else:
            print_info("immich-memories binary not found in PATH")
        return

    if uninstall:
        if uninstall_scheduler():
            print_success("Scheduler removed")
        else:
            print_info("No scheduler found to remove")
        return

    try:
        result = install_scheduler(hour, minute, cooldown, config_path=config_path, force=force)
    except FileNotFoundError:
        print_info("immich-memories binary not found in PATH")
        return
    except StaleScheduledCodeError as exc:
        print_error(str(exc))
        ctx.exit(1)

    print_success(f"Installed {result.platform} scheduler")
    for path in result.files_written:
        print_info(f"  Written: {path}")
    print_info(f"  Activate:   {result.activate_command}")
    print_info(f"  Deactivate: {result.deactivate_command}")

    if result.platform == "launchd":
        _after_launchd_install(ctx, result, config_path)


def _after_launchd_install(
    ctx: click.Context, result: SchedulerInstallResult, config_path: Path | None
) -> None:
    from immich_memories.automation.system_scheduler import resolve_disabled_launchd_label

    if note := resolve_disabled_launchd_label():
        print_info(f"  {note}")
    if result.files_written:
        _check_local_network(ctx.obj["config"], config_path, shim=result.files_written[0])


@auto.command("test-notification")
@click.pass_context
def test_notification(ctx: click.Context) -> None:
    """Send a test notification to verify Apprise URL configuration."""
    from immich_memories.automation.notifications import (
        notification_store,
        send_test_notification,
    )

    config: Config = ctx.obj["config"]
    notif = config.notifications

    # Nothing sent is a failure whatever the reason: scripts read the exit code.
    if not notif.enabled:
        print_error("Notifications are disabled — set notifications.enabled: true in config")
        ctx.exit(1)
    if not notif.urls:
        print_error("No notification URLs configured — add URLs to notifications.urls in config")
        ctx.exit(1)

    if not send_test_notification(
        notif.urls,
        store=notification_store(config),
        attach_thumbnail=notif.attach_thumbnail,
        cooldown_hours=notif.cooldown_hours,
    ):
        print_error("Test notification failed — check URLs and apprise installation")
        ctx.exit(1)
    print_success("Test notification sent successfully")


def register_auto_commands(cli_group: click.Group) -> None:
    """Register the auto command group on the main CLI group."""
    cli_group.add_command(auto)


def _print_last_run_model_spend(config: Config, last_run: dict | None) -> None:
    """What the last automatic run spent on the model, if anything.

    The same line `runs show` prints, from the same stored totals -- an
    unattended run is exactly the one nobody watched, so its bill has to be
    visible without going looking for it.
    """
    if not last_run or not last_run.get("run_id"):
        return
    from immich_memories.cli._run_summary import render_llm_totals
    from immich_memories.tracking import RunDatabase

    run = RunDatabase(open_store(config)).get_run(last_run["run_id"])
    line = render_llm_totals(getattr(run, "llm_metrics", None) or {}) if run else ""
    if line:
        print_info(line.replace("\n", " — ").strip())
