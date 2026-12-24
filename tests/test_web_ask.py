"""A film from a sentence in the browser: the dry run as a preview, then the same cut as the CLI."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest

from immich_memories.config.loader import Config
from immich_memories.web.job_routes import cli_executable
from tests.web_api_fixtures import api_client, config_in


def _full_tier(tmp_path: Path) -> Config:
    config = Config.model_validate(
        {
            "tier": "full",
            "llm": {
                "enabled": True,
                "base_url": "http://reader.invalid/v1",
                "model": "small-reader",
            },
        }
    )
    config.cache = config_in(tmp_path).cache
    return config


def test_the_sentence_box_is_there_on_the_model_tier_only(tmp_path):
    reduced = config_in(tmp_path)

    assert api_client(_full_tier(tmp_path)).get("/api/v1/ask").json()["available"] is True
    answer = api_client(reduced).get("/api/v1/ask").json()
    assert answer == {"available": False, "tier": reduced.tier}


TRANSLATION = {
    "request": "our cat along the years",
    "blocks": [{"head": "VERDICT", "lines": ["possible: 14 pictures"]}],
    "pool": {"pictures": 14, "photos": 14, "videos": 0},
    "rules": {
        "checked": 14,
        "passed": 13,
        "unread": 0,
        "drops": [
            {
                "rule": "held for review",
                "why": "only your clearance lifts it",
                "count": 1,
                "examples": ["cat-3"],
            }
        ],
        "at_cut": [{"rule": "look-alikes", "why": "a shot that repeats one already in the cut"}],
        "lifted": [{"rule": "provenance", "why": "forwarded pictures stay"}],
    },
    "verdict": "possible",
    "why": "14 pictures",
    "film": {"route": "pool", "line": "the engine films the pool", "outcome": "14 pictures"},
    "preparation": None,
    "unfinished_period": None,
}


def _dry_run_cli(tmp_path: Path) -> tuple[Path, Path]:
    """A stand-in `immich-memories` that keeps its argv and writes the translation it is asked for."""
    recorder = tmp_path / "argv.json"
    fake = tmp_path / "immich-memories"
    fake.write_text(
        f"#!{sys.executable}\nimport json, pathlib, sys\nargs = sys.argv[1:]\n"
        f"open({str(recorder)!r}, 'w').write(json.dumps(args))\n"
        "if '--ask-trace' in args:\n"
        "    kept = pathlib.Path(args[args.index('--ask-trace') + 1])\n"
        "    kept.parent.mkdir(parents=True, exist_ok=True)\n"
        f"    kept.write_text({json.dumps(TRANSLATION)!r})\n"
    )
    fake.chmod(0o755)
    return fake, recorder


def _finished(client, job_id):
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        job = client.get(f"/api/v1/jobs/{job_id}").json()
        if job["status"] != "running":
            return job
        time.sleep(0.05)
    pytest.fail("job never finished")


def test_a_preview_is_the_dry_run_and_reads_back_the_translation_it_kept(tmp_path):
    fake, recorder = _dry_run_cli(tmp_path)
    client = api_client(_full_tier(tmp_path))
    # WHY: the real CLI child reads the store and asks the model; this checks what the web runs.
    client.app.dependency_overrides[cli_executable] = lambda: str(fake)

    started = client.post("/api/v1/ask/preview", json={"sentence": "our cat along the years"})

    assert started.status_code == 202
    job = _finished(client, started.json()["id"])
    argv = json.loads(recorder.read_text())
    assert job["status"] == "succeeded" and job["kind"] == "ask"
    assert "--ask=our cat along the years" in argv and "--dry-run" in argv
    assert job["command"] == "immich-memories generate '--ask=our cat along the years' --dry-run"
    assert client.get(f"/api/v1/ask/preview/{job['id']}").json() == TRANSLATION


def test_an_unprepared_window_s_preview_carries_the_warning(tmp_path):
    """#2045: the preview (a dry run) shows the count and the estimate up front, before
    the browser commits to making the film; the dry run itself never prepares anything."""
    unprepared = {
        **TRANSLATION,
        "preparation": {
            "pictures": 1240,
            "estimated_seconds": 372.0,
            "message": (
                "1,240 pictures in this period aren't prepared yet; preparing them first "
                "takes about 6 min"
            ),
        },
    }
    recorder = tmp_path / "argv.json"
    fake = tmp_path / "immich-memories"
    fake.write_text(
        f"#!{sys.executable}\nimport json, pathlib, sys\nargs = sys.argv[1:]\n"
        f"open({str(recorder)!r}, 'w').write(json.dumps(args))\n"
        "if '--ask-trace' in args:\n"
        "    kept = pathlib.Path(args[args.index('--ask-trace') + 1])\n"
        "    kept.parent.mkdir(parents=True, exist_ok=True)\n"
        f"    kept.write_text({json.dumps(unprepared)!r})\n"
    )
    fake.chmod(0o755)
    client = api_client(_full_tier(tmp_path))
    # WHY: the real CLI child reads the store and asks the model; this checks what the page reads.
    client.app.dependency_overrides[cli_executable] = lambda: str(fake)

    started = client.post("/api/v1/ask/preview", json={"sentence": "our cat along the years"})
    job = _finished(client, started.json()["id"])

    preview = client.get(f"/api/v1/ask/preview/{job['id']}").json()
    assert preview["preparation"]["pictures"] == 1240
    assert "6 min" in preview["preparation"]["message"]


def test_a_preview_scopes_its_pool_to_the_chosen_accounts(tmp_path):
    """A household picks accounts on the same page the sentence box lives on (#2044): the
    preview must read the pool through those accounts too, or it can show pictures the
    eventual film (which does carry them, `CutBrief.accounts`) would never have counted."""
    fake, recorder = _dry_run_cli(tmp_path)
    client = api_client(_full_tier(tmp_path))
    # WHY: the real CLI child reads the store and asks the model; this checks what the web runs.
    client.app.dependency_overrides[cli_executable] = lambda: str(fake)

    started = client.post(
        "/api/v1/ask/preview",
        json={"sentence": "our cat along the years", "accounts": ["partner"]},
    )

    assert started.status_code == 202
    job = _finished(client, started.json()["id"])
    argv = json.loads(recorder.read_text())
    assert job["status"] == "succeeded"
    assert "--accounts=partner" in argv


def test_an_old_client_sending_no_accounts_field_still_starts_a_plain_preview(tmp_path):
    """`accounts` is new (#2044); a client built before it exists sends a bare
    `{"sentence": ...}` body with no `accounts` key at all. The field must default, not
    reject the request or crash the route."""
    fake, recorder = _dry_run_cli(tmp_path)
    client = api_client(_full_tier(tmp_path))
    # WHY: the real CLI child reads the store and asks the model; this checks what the web runs.
    client.app.dependency_overrides[cli_executable] = lambda: str(fake)

    started = client.post("/api/v1/ask/preview", json={"sentence": "our cat along the years"})

    assert started.status_code == 202
    job = _finished(client, started.json()["id"])
    argv = json.loads(recorder.read_text())
    assert job["status"] == "succeeded"
    assert not any(arg.startswith("--accounts") for arg in argv)


def test_off_the_model_tier_a_preview_is_refused_and_no_job_starts(tmp_path):
    client = api_client(config_in(tmp_path))

    refused = client.post("/api/v1/ask/preview", json={"sentence": "our cat along the years"})

    assert refused.status_code == 422
    assert "model tier" in refused.json()["detail"]
    assert client.get("/api/v1/jobs/active").json() is None


@pytest.mark.parametrize("typed", ["", "   "])
@pytest.mark.parametrize("route", ["/api/v1/ask/preview", "/api/v1/cuts", "/api/v1/cuts/command"])
def test_a_sentence_with_no_words_is_refused_before_any_job_starts(tmp_path, route, typed):
    client = api_client(_full_tier(tmp_path))
    field = "sentence" if route.endswith("preview") else "ask"

    refused = client.post(route, json={field: typed})

    assert refused.status_code == 422
    assert "Describe the film you want." in json.dumps(refused.json())
    assert client.get("/api/v1/jobs/active").json() is None


def test_making_the_film_is_the_ordinary_cut_of_the_same_sentence(tmp_path):
    fake, recorder = _dry_run_cli(tmp_path)
    client = api_client(_full_tier(tmp_path))
    # WHY: the real CLI child reads Immich and cuts; this checks the command the web runs.
    client.app.dependency_overrides[cli_executable] = lambda: str(fake)

    started = client.post("/api/v1/cuts", json={"ask": "our cat along the years"})

    job = _finished(client, started.json()["id"])
    argv = json.loads(recorder.read_text())
    assert job["kind"] == "cut"
    assert "--ask=our cat along the years" in argv and "--no-render" in argv
    assert "--dry-run" not in argv
