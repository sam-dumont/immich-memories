"""Keep automation discovery and its real CLI child inside the fixture library."""

import subprocess
import sys
from datetime import date, datetime
from pathlib import Path

from immich_memories.automation.models import ProcessResult

# A test drops this file to make the next child fail the way a real generation
# fails: its run record already opened, then a non-zero exit.
FAIL_MARKER = "fail-next-child"


# A test that needs the calendar to stand one year later writes an ISO date here: the
# fixture library is July 2025, so a person-based suggestion (which reads the year before
# today) only exists once the clock is in 2026.
CLOCK_FILE = "fixture-clock"


def _fixture_date(state_dir: Path) -> type[date]:
    class FixtureDate(date):
        @classmethod
        def today(cls):
            clock = state_dir / CLOCK_FILE
            if clock.is_file():
                return cls.fromisoformat(clock.read_text().strip())
            # The fixture month has just ended and settled (`SETTLE_DAYS`): it is the one to suggest.
            return cls(2025, 8, 3)

    return FixtureDate


def _child_that_opened_its_run_then_failed(command: list[str]) -> ProcessResult:
    from immich_memories.config import get_config
    from immich_memories.db import open_store
    from immich_memories.tracking import RunDatabase
    from immich_memories.tracking.models import RunMetadata

    values = dict(arg.split("=", 1) for arg in command if arg.startswith("--") and "=" in arg)
    RunDatabase(open_store(get_config())).save_run(
        RunMetadata(
            run_id="fixture-failed-child",
            created_at=datetime.now(),
            status="failed",
            source="auto",
            memory_key=values.get("--memory-key"),
            automation_attempt_id=values["--automation-attempt-id"],
            warnings=["The fixture provider refused the render"],
        )
    )
    return ProcessResult(1, "starting the fixture render\n", "the fixture provider refused\n")


def _library_place(latitude: float, longitude: float, *_rest: object) -> dict[str, str]:
    """The fixture library's own name for the place nearest the point."""
    from tests.e2e.fake_library import ALL_PICTURES

    place = min(
        (p.place for p in ALL_PICTURES if p.place is not None),
        key=lambda q: (q.latitude - latitude) ** 2 + (q.longitude - longitude) ** 2,
    )
    return {"town": place.city, "country": place.country}


def install_fake_automation(config_path: Path, state_dir: Path) -> None:
    """Use a fixed calendar and fixture geocoder; only the editorial model is scripted."""
    from immich_memories.analysis.places import geocoder as place_geocoder
    from immich_memories.automation import candidate_discovery, runner
    from immich_memories.self_command import self_command
    from tests.e2e.cli_bootstrap import CLI_BOOTSTRAP

    candidate_discovery.date = _fixture_date(state_dir)
    # WHY: naming the fixture's places must not contact the public Nominatim service.
    place_geocoder.nominatim_fetch = lambda *_args, **_kwargs: _library_place

    def execute(command):
        marker = state_dir / FAIL_MARKER
        if marker.is_file():
            marker.unlink()
            return _child_that_opened_its_run_then_failed(command)
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                CLI_BOOTSTRAP,
                str(config_path),
                str(state_dir),
                # The runner's argv starts with this install's own CLI prefix (#1466).
                *command[len(self_command()) :],
            ],
            capture_output=True,
            text=True,
            timeout=600,
        )
        return ProcessResult(result.returncode, result.stdout, result.stderr)

    # WHY: keep the real generate command and rendering, while installing the fixture editor in its child.
    runner._execute_generate = execute


def install_hermetic_web_jobs(
    app, config_path: Path, state_dir: Path, bootstrap: str | None = None
) -> None:
    """The web client's cut and render children run the real CLI with the fixture editor.

    The same bootstrap the automation child uses, behind the `cli_executable` seam: the job
    still runs the command the page shows, only the editorial model is scripted. A test that
    scripts one more remote service passes its own `bootstrap`, which takes the same argv.
    """
    from immich_memories.web.job_routes import cli_executable
    from tests.e2e.cli_bootstrap import CLI_BOOTSTRAP

    bootstrap = bootstrap or CLI_BOOTSTRAP

    launcher = state_dir / "hermetic-immich-memories"
    launcher.parent.mkdir(parents=True, exist_ok=True)
    launcher.write_text(
        f"#!{sys.executable}\n"
        "import os, sys\n"
        f"os.execv(sys.executable, [sys.executable, '-c', {bootstrap!r}, "
        f"{str(config_path)!r}, {str(state_dir)!r}, *sys.argv[1:]])\n"
    )
    launcher.chmod(0o755)
    # WHY: the child must carry the fixture editor; the server's own patch does not cross a fork.
    app.dependency_overrides[cli_executable] = lambda: str(launcher)
