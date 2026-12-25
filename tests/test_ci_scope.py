"""A pull request runs the jobs its changed files can break, and a file nobody classified runs them all."""

from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "ci_scope.py"


@pytest.fixture(scope="module")
def ci_scope():
    spec = importlib.util.spec_from_file_location("ci_scope", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module  # dataclasses resolve the owning module by name
    spec.loader.exec_module(module)
    return module


def _running(ci_scope, paths: list[str], event: str = "pull_request") -> set[str]:
    outputs = ci_scope.scope(paths, event=event).as_outputs()
    return {name for name, value in outputs.items() if value == "true"}


ALL_JOBS = {
    "docs_site",
    "store",
    "container",
    "python",
    "unit",
    "package",
    "launch",
    "launch_postgres",
    "immich",
    "render_worker",
    "extras",
    "survey",
    "intel_mac",
}


def test_a_selection_change_runs_the_app_suites_on_sqlite_only(ci_scope):
    running = _running(
        ci_scope,
        [
            "src/immich_memories/analysis/stories/slots.py",
            "tests/test_editorial_story_slots.py",
        ],
    )

    assert running == {"python", "unit", "package", "launch", "immich", "extras"}


def test_a_docs_page_change_builds_the_site_and_runs_no_test_job(ci_scope):
    running = _running(ci_scope, ["docs-site/docs/how-it-chooses/selection.md", "ARCHITECTURE.md"])

    assert running == {"docs_only", "docs_site"}


def test_a_page_the_feature_suites_read_runs_them(ci_scope):
    # tests/integration/features/test_store_and_runs.py reads the upgrading page.
    running = _running(ci_scope, ["docs-site/docs/run/maintenance/upgrading.md"])

    assert {"docs_only", "docs_site", "launch", "immich"} == running


def test_a_survey_change_runs_the_survey_job_and_none_of_the_app_suites(ci_scope):
    running = _running(
        ci_scope,
        ["survey/app/main.py", "survey/tests/test_submit.py", "survey/README.md"],
    )

    assert running == {"survey"}


def test_survey_notes_next_to_a_docs_page_stay_docs_only_for_the_app(ci_scope):
    running = _running(ci_scope, ["survey/deploy/Dockerfile", "docs-site/docs/run/privacy.md"])

    assert running == {"survey", "docs_only", "docs_site"}


def test_the_app_side_of_the_survey_runs_the_app_suites_and_not_the_survey_job(ci_scope):
    running = _running(ci_scope, ["src/immich_memories/survey.py", "tests/test_survey.py"])

    assert "survey" not in running
    assert {"python", "unit"} <= running


def test_a_test_only_change_runs_the_unit_suite_and_nothing_heavy(ci_scope):
    running = _running(
        ci_scope, ["tests/test_editorial_story_slots.py", "tests/editorial_story_fixtures.py"]
    )

    assert running == {"python", "unit"}


def test_an_immich_client_change_runs_the_real_immich_gate(ci_scope):
    running = _running(ci_scope, ["src/immich_memories/api/immich.py"])

    assert {"immich", "launch", "unit", "package", "render_worker"} <= running
    assert not {"docs_site", "store", "container"} & running


@pytest.mark.parametrize(
    "path",
    [
        "tests/integration/immich_gate/seed.py",
        "tests/integration/native_sharing/test_owner_reads.py",
        "tests/integration/features/real_seed.py",
        "tests/e2e/fake_library.py",
        "tests/immich_fakes.py",
        "scripts/immich_gate_images.sh",
        "scripts/immich_latest_rc.py",
        "scripts/docker_pull.sh",
    ],
)
def test_the_fakes_the_seeding_and_the_gate_suites_run_the_gate(ci_scope, path):
    assert "immich" in _running(ci_scope, [path])


def test_a_web_client_change_runs_the_browser_suites_on_one_cell(ci_scope):
    running = _running(ci_scope, ["web/src/lib/RenderPanel.svelte"])

    assert running == {"unit", "package", "launch", "launch_postgres", "immich"}


def test_a_web_route_change_runs_the_browser_suites(ci_scope):
    running = _running(ci_scope, ["src/immich_memories/web/job_routes.py"])

    assert {"launch", "immich", "unit", "python"} <= running
    assert "render_worker" not in running


@pytest.mark.parametrize(
    "path",
    [
        "web/src/lib/SettingsEditor.svelte",
        "src/immich_memories/web/settings.py",
        "src/immich_memories/settings_store.py",
        "src/immich_memories/settings_edit.py",
        "src/immich_memories/config/loader.py",
        "tests/e2e/test_web_features.py",
        "src/immich_memories/store/vote_banks.py",
    ],
)
def test_a_page_a_setting_or_a_browser_test_runs_the_launch_check_on_both_stores(ci_scope, path):
    # A settings test that only fails on PostgreSQL reached main from a green pull request.
    assert {"launch", "launch_postgres"} <= _running(ci_scope, [path])


def test_the_launch_check_reads_its_own_store_scope():
    job = yaml_load(WORKFLOWS / "ci.yml")["jobs"]["launch-check"]

    assert "needs.changes.outputs.launch_postgres ==" in job["strategy"]["matrix"]["database"]


@pytest.mark.parametrize("path", ["scripts/shard_tests.py", "tests/shard_durations.json"])
def test_the_shard_split_runs_the_suites_it_splits(ci_scope, path):
    # A wrong split could drop files from every shard; only running the shards shows it.
    assert {"launch", "immich"} <= _running(ci_scope, [path])


@pytest.mark.parametrize(
    "path",
    [
        "services/render-worker/immich_memories_render_worker/worker.py",
        "src/immich_memories/processing/remote_render.py",
        "src/immich_memories/titles/rendering_service.py",
        "src/immich_memories/config/loader.py",
    ],
)
def test_the_render_worker_runs_for_itself_and_the_app_code_it_imports(ci_scope, path):
    assert "render_worker" in _running(ci_scope, [path])


def test_the_render_worker_skips_app_code_it_never_imports(ci_scope):
    assert "render_worker" not in _running(ci_scope, ["src/immich_memories/people/graph.py"])


def test_the_extras_list_names_every_test_marked_extras(ci_scope):
    marked = {
        path.relative_to(ROOT).as_posix()
        for path in (ROOT / "tests").rglob("test_*.py")
        if re.search(
            r"^\s*(@pytest\.mark\.extras|pytestmark = pytest\.mark\.extras)",
            path.read_text(encoding="utf-8"),
            re.M,
        )
    }

    assert marked <= set(ci_scope.EXTRAS_TESTS)


def test_the_extras_run_for_their_tests_and_skip_unrelated_code(ci_scope):
    assert "extras" in _running(ci_scope, ["tests/test_local_reader.py"])
    assert "extras" in _running(ci_scope, ["src/immich_memories/audio/generators/demucs_local.py"])
    assert "extras" not in _running(ci_scope, ["src/immich_memories/web/job_routes.py"])


def test_markdown_the_app_reads_is_code_not_docs(ci_scope):
    scope = ci_scope.scope(["src/immich_memories/prompts/episode_reading.md"], event="pull_request")

    assert scope.docs_only is False


@pytest.mark.parametrize(
    "path",
    [
        "src/immich_memories/store/vote_banks.py",
        "src/immich_memories/db/migrations/versions/0004_leases.py",
        "tests/store/test_timing.py",
        "alembic.ini",
    ],
)
def test_a_store_change_runs_the_postgresql_legs(ci_scope, path):
    assert ci_scope.scope([path], event="pull_request").store is True


@pytest.mark.parametrize(
    "path",
    [
        "docker/Dockerfile",
        "docker-compose.yml",
        ".dockerignore",
        "deploy/kubernetes/base/deployment.yaml",
        "services/render-worker/immich_memories_render_worker/worker.py",
        "packages/quadrants/src/quadrants/__init__.py",
        "tests/container/test_upgrade.py",
    ],
)
def test_a_change_to_what_the_image_holds_builds_and_runs_it(ci_scope, path):
    assert ci_scope.scope([path], event="pull_request").container is True


def test_an_image_change_runs_the_unit_suite_on_one_cell(ci_scope):
    running = _running(ci_scope, ["docker/Dockerfile"])

    assert running == {"container", "unit"}


EVERYTHING = {"docs_only": "false", **dict.fromkeys(ALL_JOBS, "true")}


@pytest.mark.parametrize(
    "path",
    [
        "pyproject.toml",
        "uv.lock",
        "Makefile",
        ".github/workflows/ci.yml",
        "tests/conftest.py",
        "scripts/ci_scope.py",
        "a-new-top-level-file.toml",
    ],
)
def test_a_file_every_job_depends_on_runs_everything(ci_scope, path):
    scope = ci_scope.scope(["src/immich_memories/analysis/x.py", path], event="pull_request")

    assert scope.as_outputs() == EVERYTHING


def test_a_path_no_rule_knows_runs_everything_even_beside_docs(ci_scope):
    scope = ci_scope.scope(
        ["docs-site/docs/intro.md", "a-new-top-level-file.toml"], event="pull_request"
    )

    assert scope.as_outputs() == EVERYTHING


def test_an_empty_diff_runs_everything(ci_scope):
    assert ci_scope.scope([], event="pull_request").as_outputs() == EVERYTHING


@pytest.mark.parametrize("event", ["push", "workflow_call", "workflow_dispatch", "schedule"])
def test_main_the_release_and_the_nightly_run_everything(ci_scope, event):
    # A push to main, the release (workflow_dispatch, or workflow_call from it) and the
    # nightly (schedule) are never scoped, whatever the diff holds.
    scope = ci_scope.scope(["docs-site/docs/intro.md"], event=event)

    assert scope.as_outputs() == EVERYTHING


def test_every_output_is_an_output_of_the_ci_change_scope_job():
    workflow = yaml_load(ROOT / ".github" / "workflows" / "ci.yml")
    outputs = set(workflow["jobs"]["changes"]["outputs"])
    gate = set(
        yaml_load(ROOT / ".github" / "workflows" / "immich-gate.yml")["jobs"]["changes"]["outputs"]
    )

    assert (ALL_JOBS | {"docs_only"}) - {"immich"} <= outputs
    assert {"immich", "store"} <= gate


def test_the_script_writes_github_outputs_for_a_push(tmp_path):
    sink = tmp_path / "github-output"
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--event", "push"],
        cwd=ROOT,
        env={"GITHUB_OUTPUT": str(sink), "PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=True,
    )

    written = dict(line.split("=", 1) for line in sink.read_text().splitlines())
    matrix = json.loads(written.pop("unit_matrix"))
    assert written.pop("integration_suites") == "[]"  # main checks the floor, not a diff
    assert written == EVERYTHING
    # Every Python/OS cell: Ubuntu in two shards each, macOS whole (its 5-job cap).
    assert len(matrix["include"]) == 3 * 2 + 3
    assert result.stdout.splitlines() == sink.read_text().splitlines()


def yaml_load(path: Path) -> dict:
    import yaml

    return yaml.safe_load(path.read_text(encoding="utf-8"))


# ── How the workflows read the scope ────────────────────────────────────────

WORKFLOWS = ROOT / ".github" / "workflows"
# Job -> the scope output its `if:` reads.
CI_JOBS = {
    "test": "unit",
    "test-extras": "extras",
    "test-store": "store",
    "build": "package",
    "docker": "container",
    "container-e2e": "container",
    "docs": "docs_site",
    "docs-tests": "docs_only",
    "launch-check": "launch",
    "features": "launch",
    "coverage": "unit",
    "render-worker": "render_worker",
    "survey": "survey",
}


def _on(workflow: dict) -> dict:
    return workflow.get("on") or workflow.get(True)  # PyYAML reads a bare `on:` as True


def test_ci_runs_on_every_pull_request_every_push_to_main_and_every_release_call():
    triggers = _on(yaml_load(WORKFLOWS / "ci.yml"))

    assert "pull_request" in triggers
    assert triggers["push"] == {"branches": ["main"]}
    assert "workflow_call" in triggers
    assert not (WORKFLOWS / "main-push.yml").exists()  # ci.yml on main replaced the tripwire


def test_the_immich_gate_runs_on_main_and_can_be_called_by_the_release():
    triggers = _on(yaml_load(WORKFLOWS / "immich-gate.yml"))

    assert {"pull_request", "push", "workflow_call"} <= set(triggers)


@pytest.mark.parametrize(
    ("name", "prefix"), [("ci.yml", "ci-"), ("immich-gate.yml", "immich-gate-")]
)
def test_only_a_pull_request_cancels_its_older_run(name, prefix):
    # A merge to main or a release cancelling another would leave a commit unchecked;
    # and the release calls both workflows, which must not share a group.
    concurrency = yaml_load(WORKFLOWS / name)["concurrency"]

    assert concurrency["group"] == (
        prefix + "${{ github.event_name == 'pull_request' && github.ref || github.run_id }}"
    )
    assert "github.workflow" not in concurrency["group"]


@pytest.mark.parametrize(("job", "output"), sorted(CI_JOBS.items()))
def test_each_heavy_ci_job_reads_its_own_scope(job, output):
    jobs = yaml_load(WORKFLOWS / "ci.yml")["jobs"]
    condition = " ".join(str(jobs[job]["if"]).split())

    assert f"needs.changes.outputs.{output} == 'true'" in condition
    assert "event_name" not in condition  # main and the release run it: the scope says when


def test_the_integration_coverage_runs_the_suites_the_scope_names():
    job = yaml_load(WORKFLOWS / "ci.yml")["jobs"]["integration-coverage"]
    condition = " ".join(str(job["if"]).split())
    commands = " ".join(str(step.get("run", "")) for step in job["steps"])

    assert "needs.changes.outputs.integration_suites != '[]'" in condition
    assert job["strategy"]["matrix"]["suite"] == (
        "${{ fromJSON(needs.changes.outputs.integration_suites) }}"
    )
    assert "make dev-test-integration test-integration-${{ matrix.suite }}" in commands


def test_the_assembly_suite_also_runs_on_macos_with_homebrews_ffmpeg():
    job = yaml_load(WORKFLOWS / "ci.yml")["jobs"]["integration-macos"]
    condition = " ".join(str(job["if"]).split())
    steps = job["steps"]

    assert job["runs-on"].startswith("macos")
    assert "github.event_name != 'pull_request'" in condition
    assert "contains(fromJSON(needs.changes.outputs.integration_suites), 'assembly')" in condition
    assert any(step.get("uses") == "./.github/actions/install-ffmpeg" for step in steps)
    assert "make dev-test-integration test-integration-assembly" in [s.get("run") for s in steps]


def test_the_audio_mixing_suite_also_runs_on_the_images_ffmpeg():
    """Ubuntu's FFmpeg 6.1 hid joins that the image's FFmpeg 7 cut short (#3114)."""
    job = yaml_load(WORKFLOWS / "ci.yml")["jobs"]["integration-image-ffmpeg"]
    condition = " ".join(str(job["if"]).split())

    assert "github.event_name != 'pull_request'" in condition
    assert (
        "contains(fromJSON(needs.changes.outputs.integration_suites), 'audio-mixing')" in condition
    )
    # The framing of cropped iPhone clips is checked there too: 6.1 ignores the crop (#3247).
    assert "contains(fromJSON(needs.changes.outputs.integration_suites), 'assembly')" in condition
    assert "make test-integration-audio-mixing-image-ffmpeg" in [s.get("run") for s in job["steps"]]
    ci_success = yaml_load(WORKFLOWS / "ci.yml")["jobs"]["ci-success"]
    assert "integration-image-ffmpeg" in ci_success["needs"]


def test_ci_ffmpeg_follows_the_documented_mac_setup_and_has_zscale():
    steps = yaml_load(ROOT / ".github" / "actions" / "install-ffmpeg" / "action.yml")["runs"][
        "steps"
    ]
    mac = next(step["run"] for step in steps if step["name"] == "Install FFmpeg (macOS, brew)")
    verify = next(step["run"] for step in steps if step["name"] == "Verify FFmpeg")

    assert "ffmpeg -hide_banner -filters | grep -q zscale" in mac
    assert "brew_install ffmpeg-full" in mac
    # A stalled brew must not hold the job for its whole timeout: limited, killed, retried.
    assert 'run_limited "$limit" brew install "$package"' in mac
    assert "for attempt in 1 2" in mac
    assert "HOMEBREW_NO_AUTO_UPDATE=1" in mac
    assert '"$(brew --prefix ffmpeg-full)/bin" >> "$GITHUB_PATH"' in mac
    assert "ffmpeg -version" in verify
    assert "grep zscale" in verify and "exit 1" in verify


def test_ci_success_waits_for_every_job():
    jobs = yaml_load(WORKFLOWS / "ci.yml")["jobs"]

    assert set(jobs["ci-success"]["needs"]) == set(jobs) - {"ci-success"}


def test_the_immich_gate_rollup_waits_for_every_job():
    jobs = yaml_load(WORKFLOWS / "immich-gate.yml")["jobs"]
    # The rc leg tests Immich's newest candidate: an upstream bug there never blocks a merge.
    rc_leg = {name for name in jobs if name.startswith("rc")}

    assert rc_leg == {"rc-resolve", "rc", "rc-report"}
    assert set(jobs["gate"]["needs"]) == set(jobs) - {"gate"} - rc_leg


@pytest.mark.parametrize("job", ["immich", "features"])
def test_the_real_immich_runs_read_the_immich_scope(job):
    condition = yaml_load(WORKFLOWS / "immich-gate.yml")["jobs"][job]["if"]

    assert "needs.changes.outputs.immich == 'true'" in condition


def _immich_gate(scope: str, immich: str, features: str, in_scope: str) -> int:
    step = yaml_load(WORKFLOWS / "immich-gate.yml")["jobs"]["gate"]["steps"][0]
    env = {
        "SCOPE": scope,
        "IMMICH": immich,
        "FEATURES": features,
        "IN_SCOPE": in_scope,
        "PATH": "/usr/bin:/bin",
    }
    return subprocess.run(
        ["bash", "-c", step["run"]], env=env, capture_output=True, check=False
    ).returncode


@pytest.mark.parametrize(
    ("scope", "immich", "features", "in_scope", "passes"),
    [
        ("success", "skipped", "skipped", "false", True),  # nothing a real Immich reads changed
        ("success", "success", "success", "true", True),
        ("success", "skipped", "skipped", "true", False),  # in scope but never ran
        ("success", "success", "failure", "true", False),
        ("failure", "skipped", "skipped", "", False),  # no scope, no verdict
    ],
)
def test_the_immich_gate_rollup_passes_only_what_ran_or_was_out_of_scope(
    scope, immich, features, in_scope, passes
):
    assert (_immich_gate(scope, immich, features, in_scope) == 0) is passes


# ── The unit matrix and the integration suites ──────────────────────────────


def _cells(matrix: dict) -> dict[tuple[str, str], list[dict]]:
    cells: dict[tuple[str, str], list[dict]] = {}
    for leg in matrix["include"]:
        cells.setdefault((leg["os"], leg["python-version"]), []).append(leg)
    return cells


@pytest.mark.parametrize(
    ("paths", "event", "cells"),
    [
        # A Python change on a pull request: every Ubuntu Python, one macOS.
        (["src/immich_memories/cli/__init__.py"], "pull_request", 4),
        # No Python in it (the web client alone): one cell.
        (["web/src/lib/RenderPanel.svelte"], "pull_request", 1),
        # Main and the release: the full grid, whatever changed.
        (["docs-site/docs/intro.md"], "push", 6),
    ],
)
def test_every_unit_cell_runs_each_of_its_shards_once(ci_scope, paths, event, cells):
    matrix = ci_scope.unit_matrix(ci_scope.scope(paths, event=event), event)

    assert len(_cells(matrix)) == cells
    for legs in _cells(matrix).values():
        [total] = {leg["shards"] for leg in legs}
        assert sorted(leg["shard"] for leg in legs) == list(range(1, total + 1))


@pytest.mark.parametrize(
    ("event", "macos", "ubuntu"),
    [("pull_request", 2, 2), ("push", 1, 2), ("workflow_call", 1, 2), ("schedule", 1, 2)],
)
def test_macos_cells_run_whole_outside_a_pull_request(ci_scope, event, macos, ubuntu):
    # Main and the release run three macOS cells; sharded, six jobs against a cap of five.
    python = ci_scope.scope(["src/immich_memories/cli/__init__.py"], event=event)
    shards = {
        cell: legs[0]["shards"]
        for cell, legs in _cells(ci_scope.unit_matrix(python, event)).items()
    }

    assert {n for (os_name, _), n in shards.items() if os_name.startswith("macos")} == {macos}
    assert {n for (os_name, _), n in shards.items() if os_name.startswith("ubuntu")} == {ubuntu}


@pytest.mark.parametrize("event", ["pull_request", "push"])
def test_one_cell_records_the_coverage_in_all_its_shards(ci_scope, event):
    found = ci_scope.scope(["src/immich_memories/cli/__init__.py"], event=event)
    legs = [leg for leg in ci_scope.unit_matrix(found, event)["include"] if leg["coverage"]]

    assert {(leg["os"], leg["python-version"]) for leg in legs} == {ci_scope.COVERAGE_CELL}
    assert sorted(leg["shard"] for leg in legs) == list(range(1, ci_scope.UNIT_SHARDS + 1))


@pytest.mark.parametrize(
    ("paths", "suites"),
    [
        (["src/immich_memories/titles/renderer.py"], ["titles"]),
        (["src/immich_memories/processing/clips.py"], ["assembly", "processing"]),
        (
            ["src/immich_memories/processing/remote_render.py"],
            ["assembly", "processing", "render-worker"],
        ),
        (["src/immich_memories/photos/animator.py"], ["photos"]),
        (["src/immich_memories/audio/mixer.py"], ["audio-mixing"]),
        (
            ["src/immich_memories/processing/streaming_audio.py"],
            ["assembly", "audio-mixing", "processing"],
        ),
        (["src/immich_memories/generate.py"], ["assembly"]),
        (["src/immich_memories/delivery_timestamp.py"], ["assembly", "audio-mixing"]),
        (["src/immich_memories/speech/fireredvad.py"], ["assembly"]),
        (["src/immich_memories/analysis/runtime/ports.py"], ["assembly"]),
        (["src/immich_memories/analysis/clips/speech.py"], ["assembly"]),
        (["services/render-worker/immich_memories_render_worker/worker.py"], ["render-worker"]),
        (["src/immich_memories/cli/__init__.py", "README.md", "tests/test_x.py"], []),
        (["src/immich_memories/titles/fonts/readme.txt"], []),  # not Python
    ],
)
def test_a_change_runs_the_integration_suites_that_reach_it(ci_scope, paths, suites):
    assert ci_scope.integration_suites(paths) == suites


def test_every_integration_suite_has_a_target_that_writes_its_coverage(ci_scope):
    makefile = (ROOT / "Makefile").read_text()
    suites = {suite for _, names in ci_scope.INTEGRATION_SUITES for suite in names}

    for suite in suites:
        assert re.search(rf"^test-integration-{suite}:", makefile, re.M), suite


def test_only_a_pull_request_runs_the_integration_coverage(ci_scope):
    titles = ["src/immich_memories/titles/renderer.py"]

    assert ci_scope.outputs(titles, event="pull_request")["integration_suites"] == '["titles"]'
    assert ci_scope.outputs(titles, event="push")["integration_suites"] == "[]"


def test_the_intel_mac_install_runs_on_an_intel_runner_but_not_on_every_push():
    job = yaml_load(WORKFLOWS / "ci.yml")["jobs"]["intel-mac"]
    condition = " ".join(str(job["if"]).split())

    assert job["runs-on"] == "macos-15-intel"
    assert "needs.changes.outputs.intel_mac == 'true'" in condition
    assert "github.event_name != 'push'" in condition  # the release and the nightly run it
    assert "make intel-mac-smoke" in [step.get("run") for step in job["steps"]]


def test_only_what_can_drop_the_intel_mac_runs_its_install_on_a_pull_request(ci_scope):
    assert "intel_mac" not in _running(ci_scope, ["src/immich_memories/api/immich.py"])
    assert "intel_mac" in _running(ci_scope, ["uv.lock"])
