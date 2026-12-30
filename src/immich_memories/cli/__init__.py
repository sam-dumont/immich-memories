"""Command-line interface for Immich Memories."""

from __future__ import annotations

import ipaddress
import logging
import os
from pathlib import Path

# WHY: the kernel library prints a banner to stdout at import time and init
# time, which corrupts the Rich Live display. Must be set before ANY module
# imports it (title rendering, preflight); titles/gpu_kernel_backend.py sets
# the same pair for every other entry point.
os.environ.setdefault("ENABLE_QUADRANTS_HEADER_PRINT", "0")
os.environ.setdefault("QD_LOG_LEVEL", "error")

import click

from immich_memories import __version__
from immich_memories.audio.generators.flash_environment import ATTRIBUTION_TEXT
from immich_memories.cli._helpers import console, print_error, print_info, print_success
from immich_memories.config import Config, get_config, init_config_dir, load_config

# Re-export helpers so external code can still do `from immich_memories.cli import console` etc.
__all__ = ["console", "main", "print_error", "print_info", "print_success"]


def _is_loopback_host(host: str) -> bool:
    """Return whether a UI bind target is unambiguously local-only."""
    normalized = host.strip().strip("[]").rstrip(".").lower()
    if normalized == "localhost":
        return True
    try:
        return ipaddress.ip_address(normalized).is_loopback
    except ValueError:
        return False


def _warn_about_unauthenticated_external_bind(config: Config, host: str) -> None:
    """Warn before a stateful unauthenticated UI listens beyond loopback."""
    if config.auth.enabled or _is_loopback_host(host):
        return
    click.echo(
        f"Warning: authentication is disabled while the UI binds to {host}. "
        "Any client that can reach this address can use the app. "
        "The UI is single-user, single-replica; enable authentication before exposing it.",
        err=True,
    )


def _quiet_request_logs(level: str | None) -> None:
    """One line per request buries every command's own output; -v shows them again."""
    if level != "DEBUG":
        for name in ("httpx", "httpcore", "httpx2", "httpcore2"):
            logging.getLogger(name).setLevel(logging.WARNING)


def _load_cli_config(ctx: click.Context, config: str | None, preset: str | None) -> None:
    """Load and validate the config into ctx.obj; a broken file ends the command with one message."""
    import sys

    import yaml
    from pydantic import ValidationError

    from immich_memories.cli._config_errors import format_validation_error, format_yaml_error
    from immich_memories.settings_store import SettingsUnavailable

    try:
        if config:
            config_path = Path(config).expanduser().resolve()
            ctx.obj["config"] = load_config(config_path)
            ctx.obj["config_path"] = config_path
        else:
            ctx.obj["config"] = get_config()
            ctx.obj["config_path"] = None
        if preset:
            from immich_memories.config.presets import apply_preset

            ctx.obj["config"].preset = preset
            apply_preset(ctx.obj["config"])
    except ValidationError as e:
        print_error(format_validation_error(e))
        sys.exit(1)
    except yaml.YAMLError as e:
        print_error(format_yaml_error(e))
        sys.exit(1)
    except SettingsUnavailable as e:
        print_error(str(e))
        sys.exit(1)


class _MemoriesGroup(click.Group):
    """The command group, ending a run whose Immich stopped answering with its one message."""

    def parse_args(self, ctx: click.Context, args: list[str]) -> list[str]:
        # The group callback runs before a subcommand's --help is parsed, so remember it here.
        ctx.meta["help_requested"] = "--help" in args
        ctx.meta["raw_args"] = tuple(args)
        return super().parse_args(ctx, args)

    def invoke(self, ctx: click.Context) -> object:
        from sqlalchemy.exc import SQLAlchemyError

        from immich_memories.api.immich import ImmichStoppedAnswering
        from immich_memories.db.automatic_upgrade import StoreUpgradeHeld
        from immich_memories.db.newer_store import StoreFromNewerVersion
        from immich_memories.storage_errors import storage_failure_message

        try:
            return super().invoke(ctx)
        except (ImmichStoppedAnswering, StoreFromNewerVersion, StoreUpgradeHeld) as error:
            raise click.ClickException(str(error)) from error
        except (OSError, SQLAlchemyError) as error:
            if message := storage_failure_message(error):
                raise click.ClickException(message) from error
            raise


@click.group(cls=_MemoriesGroup)
@click.version_option(
    version=__version__,
    message=f"%(prog)s, version %(version)s\nFilm music: {ATTRIBUTION_TEXT}",
)
@click.option("--config", "-c", type=click.Path(), help="Path to config file")
@click.option(
    "--preset",
    type=click.Choice(["fast"]),
    default=None,
    help="Config preset for this run: fast = CPU-only/NAS profile (1080p h264, medium quality, "
    "fast encoder preset, static title backgrounds). It changes nothing about what the editor "
    "reads. Anything you set explicitly wins",
)
@click.option(
    "--verbose",
    "-v",
    is_flag=True,
    help="Log at DEBUG level. Shorthand for --log-level DEBUG",
)
@click.option(
    "--log-level",
    type=click.Choice(["DEBUG", "INFO", "WARNING", "ERROR"], case_sensitive=False),
    default=None,
    help="Log level for this run (default: IMMICH_MEMORIES_LOG_LEVEL or INFO)",
)
@click.pass_context
def main(
    ctx: click.Context,
    config: str | None,
    preset: str | None,
    verbose: bool,
    log_level: str | None,
) -> None:
    """Immich Memories.

    Watch your memories again, in films you can make your own.

    Film music: ACE Music (https://acemusic.ai)
    """
    from immich_memories import process_start

    process_start.mark("imports")
    ctx.ensure_object(dict)

    # Configure logging early
    from immich_memories.logging_config import configure_logging

    level = "DEBUG" if verbose else (log_level.upper() if log_level else None)
    configure_logging(level=level)
    ctx.obj["log_level"] = level
    from immich_memories.tracking import otel

    # Before any work, so the first span already joins the trace that started this process.
    otel.setup()
    if ctx.invoked_subcommand:
        # Closed by click once the command returns: startup, the run and what follows nest here.
        ctx.with_resource(otel.command(ctx.invoked_subcommand, started=process_start.started()))
    _quiet_request_logs(level)
    if ctx.meta.get("help_requested"):
        return

    # An explicit config belongs to its own installation, including under launchd.
    if not config:
        init_config_dir()

    _load_cli_config(ctx, config, preset)

    # Config inspection must stay read-only, including when its default cache is absent.
    # `runs` decides for itself: reading history needs no scratch, and with another
    # installation's -c config it would create one in this home.
    if ctx.invoked_subcommand and ctx.invoked_subcommand not in ("config", "runs"):
        from immich_memories.security import runtime_scratch

        ctx.with_resource(runtime_scratch(ctx.obj["config"].cache.cache_path))

    from immich_memories.store_migration_notice import log_store_migration_warnings

    log_store_migration_warnings(ctx.obj["config"])

    # Registered after the config has loaded, so the import never runs inside a config load.
    # The `store` commands manage imports, backups and restores by hand.
    if ctx.invoked_subcommand != "store":
        from immich_memories.store.legacy_imports import enable_first_open_import

        enable_first_open_import()
    if ctx.invoked_subcommand in ("ui", "generate", "auto"):
        from immich_memories.db import open_store

        open_store(ctx.obj["config"])

    from immich_memories.cli.survey_cmd import invite_at_start

    invite_at_start(ctx, ctx.obj["config"])
    process_start.mark("config")


@main.command()
@click.option(
    "--port", "-p", default=None, type=int, help="Port to run the UI on (default: config or 8080)"
)
@click.option(
    "--host",
    "-h",
    default=None,
    help="Host to bind to (default: config or 127.0.0.1). -h is --host here; use --help for help",
)
@click.option(
    "--reload/--no-reload", default=False, help="Enable hot reload (for development only)"
)
@click.pass_context
def ui(ctx: click.Context, port: int | None, host: str | None, reload: bool) -> None:
    """Launch the web client: make, review, refine and render memories in the browser."""
    config: Config = ctx.obj["config"]
    # A generated password nobody chose keeps the localhost default; --host opens it up.
    chosen_sign_in = config.auth.enabled and not config.auth.generates_login
    host = host or config.server.effective_host(auth_enabled=chosen_sign_in)
    port = port or config.server.port
    _warn_about_unauthenticated_external_bind(config, host)
    print_info(f"Starting Immich Memories UI on http://{host}:{port}")

    from immich_memories.web.server import main as ui_main

    try:
        ui_main(port=port, host=host, reload=reload, log_level=ctx.obj.get("log_level"))
    except KeyboardInterrupt:
        print_info("Shutting down...")


# Register all sub-command groups
from immich_memories.cli.auth_cmd import register_auth_commands  # noqa: E402
from immich_memories.cli.auto_cmd import register_auto_commands  # noqa: E402
from immich_memories.cli.capabilities_cmd import register_capabilities_command  # noqa: E402
from immich_memories.cli.config_cmd import register_config_commands  # noqa: E402
from immich_memories.cli.feedback_cmd import register_feedback_command  # noqa: E402
from immich_memories.cli.generate import register_generate_commands  # noqa: E402
from immich_memories.cli.hardware_cmd import register_hardware_commands  # noqa: E402
from immich_memories.cli.models_cmd import register_models_commands  # noqa: E402
from immich_memories.cli.music_cmd import register_music_commands  # noqa: E402
from immich_memories.cli.people_cmd import register_people_commands  # noqa: E402
from immich_memories.cli.pictures_cmd import register_pictures_commands  # noqa: E402
from immich_memories.cli.prepare_cmd import register_prepare_commands  # noqa: E402
from immich_memories.cli.report import register_report_commands  # noqa: E402
from immich_memories.cli.runs import register_runs_commands  # noqa: E402
from immich_memories.cli.special_days_cmd import register_special_day_commands  # noqa: E402
from immich_memories.cli.store_cmd import register_store_commands  # noqa: E402
from immich_memories.cli.survey_cmd import register_survey_command  # noqa: E402
from immich_memories.cli.titles import register_titles_commands  # noqa: E402
from immich_memories.cli.tracks_cmd import register_tracks_commands  # noqa: E402
from immich_memories.cli.version_cmd import register_version_command  # noqa: E402

register_report_commands(main)
register_feedback_command(main)
register_generate_commands(main)
register_config_commands(main)
register_capabilities_command(main)
register_hardware_commands(main)
register_titles_commands(main)
register_music_commands(main)
register_runs_commands(main)
register_pictures_commands(main)
register_special_day_commands(main)
register_people_commands(main)
register_prepare_commands(main)
register_models_commands(main)
register_auto_commands(main)
register_store_commands(main)
register_tracks_commands(main)
register_version_command(main)
register_survey_command(main)
register_auth_commands(main)


if __name__ == "__main__":
    main()
