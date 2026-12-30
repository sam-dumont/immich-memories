"""The browser starts the real commands; these checks watch what it asks the CLI to run."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest

from immich_memories.web.job_routes import cli_executable
from tests.web_api_fixtures import api_client, config_in, save_run

RUN = "20260927_090000_beef"


@pytest.fixture
def client(tmp_path):
    config = config_in(tmp_path)
    save_run(config, RUN)
    recorder = tmp_path / "argv.json"
    fake = tmp_path / "immich-memories"
    fake.write_text(
        f"#!{sys.executable}\nimport json, os, sys\n"
        # WHY: tests poll for the file and read it at once; a rename never shows it half-written.
        f"open({str(recorder)!r} + '.tmp', 'w').write(json.dumps(sys.argv[1:]))\n"
        f"os.replace({str(recorder)!r} + '.tmp', {str(recorder)!r})\n"
    )
    fake.chmod(0o755)
    client = api_client(config)
    # WHY: the real CLI child needs Immich; these checks are about the command the web runs.
    client.app.dependency_overrides[cli_executable] = lambda: str(fake)
    client.recorded = recorder
    return client


def _finished(client, job_id):
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        job = client.get(f"/api/v1/jobs/{job_id}").json()
        if job["status"] != "running":
            return job
        time.sleep(0.05)
    pytest.fail("job never finished")


def test_a_cut_runs_generate_no_render_and_shows_the_command_a_person_would_type(client):
    started = client.post(
        "/api/v1/cuts", json={"memory_type": "monthly_highlights", "year": 2024, "month": 6}
    )

    assert started.status_code == 202
    job = _finished(client, started.json()["id"])
    argv = json.loads(client.recorded.read_text())
    assert job["status"] == "succeeded"
    assert argv[0] == "generate" or argv[2] == "generate"
    assert "--memory-type=monthly_highlights" in argv and "--no-render" in argv
    assert job["command"] == (
        "immich-memories generate --memory-type=monthly_highlights --year=2024 --month=6 --no-render"
    )


def test_a_render_runs_runs_render_with_its_revision_and_a_progress_file(client):
    started = client.post(f"/api/v1/runs/{RUN}/renders", json={"revision": 2, "music": "none"})

    job = _finished(client, started.json()["id"])
    argv = json.loads(client.recorded.read_text())
    assert job["status"] == "succeeded"
    assert argv[argv.index("runs") : argv.index("runs") + 3] == ["runs", "render", RUN]
    assert "--revision=2" in argv and "--no-music" in argv and "--progress-file" in argv
    assert job["command"] == f"immich-memories runs render {RUN} --revision=2 --no-music"
    assert client.post("/api/v1/runs/never/renders", json={}).status_code == 404


def test_every_render_flag_the_web_can_send_is_one_runs_render_accepts():
    from immich_memories.cli import main
    from immich_memories.web.job_routes import RenderOptions

    render = main.commands["runs"].commands["render"]
    accepted = {name for param in render.params for name in (*param.opts, *param.secondary_opts)}
    everything = RenderOptions(
        revision=1,
        title="t",
        subtitle="s",
        transition="cut",
        resolution="1080p",
        orientation="auto",
        format="mp4",
        no_music=True,
        music_volume=0.4,
        add_date=True,
        add_place=True,
        privacy_mode=True,
        upload_to_immich=True,
        album="a",
        llm_title=False,
    )

    emitted = {flag.split("=")[0] for flag in everything.flags(Path("/music/track.mp3"))}

    assert emitted <= accepted, emitted - accepted


def test_who_names_the_film_is_left_to_generate_unless_the_owner_says():
    from immich_memories.web.job_routes import RenderOptions

    def naming(choice):
        return [f for f in RenderOptions(llm_title=choice).flags() if "llm-title" in f]

    assert naming(None) == []
    assert naming(True) == ["--llm-title"]
    assert naming(False) == ["--no-llm-title"]


def test_the_brief_picks_from_the_library_s_named_people_and_albums(tmp_path):
    from types import SimpleNamespace

    from immich_memories.web.library import immich_client

    class Library:
        def get_all_people(self):
            return [
                SimpleNamespace(id="2", name="zoé"),
                SimpleNamespace(id="1", name="Ana"),
                SimpleNamespace(id="3", name=""),
                SimpleNamespace(id="4", name="Bo"),
            ]

        def list_albums(self):
            return [
                SimpleNamespace(id="a", name="Trip", asset_count=40),
                SimpleNamespace(id="b", name="Trip", asset_count=300),
            ]

    client = api_client(config_in(tmp_path))
    # WHY: Immich is the external boundary; the unit tier has no library to read.
    client.app.dependency_overrides[immich_client] = lambda: Library()

    # Before a people scan there is no count to go by: Immich's own order (most pictured first).
    assert [p["name"] for p in client.get("/api/v1/people").json()] == ["zoé", "Ana", "Bo"]
    # Largest first, each with its id: two albums may share a name, and --from-album takes either.
    assert [(a["id"], a["asset_count"]) for a in client.get("/api/v1/albums").json()] == [
        ("b", 300),
        ("a", 40),
    ]


def test_the_page_shows_the_command_its_brief_stands_for_before_running_it(client):
    shown = client.post(
        "/api/v1/cuts/command", json={"memory_type": "year_in_review", "year": 2023}
    )

    assert shown.json() == {
        "command": "immich-memories generate --memory-type=year_in_review --year=2023 --no-render"
    }


def test_rescanning_people_runs_people_scan(client):
    started = client.post("/api/v1/roster/scan")

    job = _finished(client, started.json()["id"])
    argv = json.loads(client.recorded.read_text())
    assert job["status"] == "succeeded" and argv[-2:] == ["people", "scan"]
    assert job["command"] == "immich-memories people scan"


@pytest.mark.parametrize("music", ["auto", "recordings", "song"])
def test_what_plays_is_said_in_a_word(client, music):
    started = client.post(f"/api/v1/runs/{RUN}/renders", json={"music": music})

    assert started.json()["command"] == f"immich-memories runs render {RUN} --music={music}"


def test_music_is_previewed_by_music_preview_uploaded_and_played_back(client, tmp_path):
    started = client.post(f"/api/v1/runs/{RUN}/music-preview")
    job = _finished(client, started.json()["id"])
    argv = json.loads(client.recorded.read_text())
    assert job["status"] == "succeeded" and argv[argv.index("music") + 1] == "preview"
    assert "--progress-file" in argv and job["command"] == f"immich-memories music preview {RUN}"

    from tests.generated_audio_fixtures import write_audio

    track = tmp_path / "song.wav"
    write_audio(track, 0.1)
    payload = track.read_bytes()
    uploaded = client.post("/api/v1/music", files={"file": ("song.wav", payload, "audio/wav")})
    refused = client.post("/api/v1/music", files={"file": ("notes.txt", b"hi", "text/plain")})
    played = client.get(f"/api/v1/music/{uploaded.json()['id']}")

    assert uploaded.status_code == 201 and played.content == payload
    assert refused.status_code == 422
    assert client.get("/api/v1/music/..%2F..%2Fsecret").status_code == 404

    render = client.post(f"/api/v1/runs/{RUN}/renders", json={"music": uploaded.json()["id"]})
    _finished(client, render.json()["id"])
    argv = json.loads(client.recorded.read_text())
    assert any(flag.startswith("--music=") and flag.endswith(".wav") for flag in argv)


def test_a_music_preview_is_only_started_for_a_run_with_a_saved_cut(client):
    for run_id in ("never", "--help"):
        assert client.post(f"/api/v1/runs/{run_id}/music-preview").status_code == 404
    assert not client.recorded.exists()


def test_a_first_cut_moves_its_bar_by_the_stage_without_a_whole_cut_estimate(client, tmp_path):
    from immich_memories.operations.cut_progress import StageUpdate
    from immich_memories.operations.editorial_attempt import EditorialAttempt

    started = client.post("/api/v1/cuts", json={"memory_type": "year_in_review", "year": 2023})
    job_id = started.json()["id"]
    root = tmp_path / "cache" / "editorial-runs" / f"web-{job_id}"
    with EditorialAttempt(root, request={"key": "k"}) as attempt:
        # The estimate is measured from this stage's own work, so it needs two samples.
        attempt.stage(StageUpdate("previews", done=30, total=120))
        time.sleep(0.2)
        attempt.stage(StageUpdate("previews", done=60, total=120))
        progress = client.get(f"/api/v1/jobs/{job_id}").json()["progress"]

    # No finished run to measure the whole cut from: the bar follows the stage instead of 0%.
    assert (progress["done"], progress["total"], progress["fraction"]) == (60, 120, 0.5)
    # 30 pictures took ~0.2 s, so the 60 left are ~0.4 s away.
    assert progress["remaining_seconds"] is None
    assert 0.2 < progress["stage_remaining_seconds"] < 5


def test_a_measured_whole_cut_estimate_drives_the_bar_over_the_stage(client, tmp_path, monkeypatch):
    from dataclasses import replace

    from immich_memories.operations.cut_progress import StageClock, StageUpdate
    from immich_memories.operations.editorial_attempt import EditorialAttempt

    # WHY: the whole-cut numbers come from the previous run's spans, which the clock reads
    # from the store (tests/test_span_progress.py covers that arithmetic); this test is
    # about the job route carrying a measured record to the client.
    monkeypatch.setattr(
        StageClock,
        "measure",
        lambda _clock, update: replace(update, total_fraction=0.2, total_remaining_seconds=300.0),
    )
    started = client.post("/api/v1/cuts", json={"memory_type": "year_in_review", "year": 2023})
    job_id = started.json()["id"]
    root = tmp_path / "cache" / "editorial-runs" / f"web-{job_id}"
    with EditorialAttempt(root, request={"key": "k"}) as attempt:
        attempt.stage(StageUpdate("previews", done=60, total=120))
        progress = client.get(f"/api/v1/jobs/{job_id}").json()["progress"]

    assert (progress["fraction"], progress["remaining_seconds"]) == (0.2, 300.0)


def test_an_unprepared_window_surfaces_its_warning_as_the_cuts_progress(client, tmp_path):
    """#2045: before any attempt exists, a cut's bar shows the preparation warning."""
    from immich_memories.cli.progress_file import progress_beside as _ask_progress_file
    from immich_memories.cli.progress_file import write_progress

    started = client.post("/api/v1/cuts", json={"ask": "our cat along the years"})
    job_id = started.json()["id"]
    # The path the real `generate --ask` child writes for the --output this job was given.
    deadline = time.monotonic() + 20
    while not client.recorded.is_file() and time.monotonic() < deadline:
        time.sleep(0.05)
    argv = json.loads(client.recorded.read_text())
    progress_file = _ask_progress_file(argv[argv.index("--output") + 1], dry_run=False)
    assert progress_file.parent == tmp_path / "cache" / "web-jobs" / "progress"

    write_progress(
        progress_file,
        {
            "phase": "preparing",
            "message": "1,240 pictures in this period aren't prepared yet; preparing "
            "them first takes about 6 min",
            "fraction": 0.0,
            "remaining_seconds": 360.0,
        },
    )
    progress = client.get(f"/api/v1/jobs/{job_id}").json()["progress"]

    assert progress["label"] == (
        "1,240 pictures in this period aren't prepared yet; preparing them first takes about 6 min"
    )
    assert (progress["fraction"], progress["remaining_seconds"]) == (0.0, 360.0)


def test_a_stage_that_counts_nothing_offers_no_time_left(client, tmp_path):
    from immich_memories.operations.cut_progress import StageUpdate
    from immich_memories.operations.editorial_attempt import EditorialAttempt
    from immich_memories.progress_text import Stage

    started = client.post("/api/v1/cuts", json={"memory_type": "year_in_review", "year": 2023})
    job_id = started.json()["id"]
    root = tmp_path / "cache" / "editorial-runs" / f"web-{job_id}"
    with EditorialAttempt(root, request={"key": "k"}) as attempt:
        attempt.stage(StageUpdate(Stage.CUT_PERIOD_ACCOUNT, remaining_seconds=9.0))
        progress = client.get(f"/api/v1/jobs/{job_id}").json()["progress"]

    assert progress["remaining_seconds"] is None


def test_a_cut_sends_its_stage_key_and_params_for_the_page_to_word(client, tmp_path):
    """#1960: the page words the heading; the English label stays for older readers."""
    from immich_memories.operations.cut_progress import StageUpdate
    from immich_memories.operations.editorial_attempt import EditorialAttempt
    from immich_memories.progress_text import Stage

    started = client.post("/api/v1/cuts", json={"memory_type": "year_in_review", "year": 2023})
    job_id = started.json()["id"]
    root = tmp_path / "cache" / "editorial-runs" / f"web-{job_id}"
    with EditorialAttempt(root, request={"key": "k"}) as attempt:
        attempt.stage(StageUpdate(Stage.CUT_PERIOD_ACCOUNT, params={"month": "2023-04"}))
        progress = client.get(f"/api/v1/jobs/{job_id}").json()["progress"]
        attempt.stage(StageUpdate("videos.brand_new_pass", "analysis", 1, 4))
        unlisted = client.get(f"/api/v1/jobs/{job_id}").json()["progress"]

    assert (progress["key"], progress["params"]) == ("cut.period_account", {"month": "2023-04"})
    assert progress["label"] == "Reading the period account: 2023-04"
    # The stage before it is history, worded from its own key.
    assert unlisted["history"][-1]["key"] == "cut.period_account"
    # A pass the catalogue has not met yet still words as its scope's work, never as English.
    assert unlisted["key"] == "videos.other"


def test_a_free_text_cut_words_its_preparation_warning_on_the_page(client, tmp_path):
    from immich_memories.cli._ask_generation import _progress_reporter
    from immich_memories.cli.progress_file import progress_beside as _ask_progress_file
    from immich_memories.progress_text import Stage, coded, coded_pass

    started = client.post("/api/v1/cuts", json={"ask": "our cat along the years"})
    job_id = started.json()["id"]
    deadline = time.monotonic() + 20
    while not client.recorded.is_file() and time.monotonic() < deadline:
        time.sleep(0.05)
    argv = json.loads(client.recorded.read_text())
    report = _progress_reporter(_ask_progress_file(argv[argv.index("--output") + 1], dry_run=False))
    assert report is not None

    report(
        coded(Stage.ASK_UNPREPARED, count=1240, duration_seconds=360, duration="6 min"), 0.0, 360.0
    )
    warning = client.get(f"/api/v1/jobs/{job_id}").json()["progress"]
    report(coded_pass("previews", done=31, total=1240), 0.025, 350.0)
    preparing = client.get(f"/api/v1/jobs/{job_id}").json()["progress"]

    assert warning["key"] == "ask.unprepared"
    assert warning["params"] == {"count": "1240", "duration_seconds": "360", "duration": "6 min"}
    assert warning["label"] == (
        "1240 pictures in this period aren't prepared yet; preparing them first takes about 6 min"
    )
    assert (preparing["key"], preparing["done"], preparing["total"]) == ("previews", 31, 1240)
    assert preparing["unit"] == "pictures"


def test_a_render_sends_its_stage_key_and_keeps_the_english_message(tmp_path):
    from immich_memories.cli.progress_file import progress_writer
    from immich_memories.progress_text import Stage, coded
    from immich_memories.web.job_routes import _render_progress
    from immich_memories.web.schemas import Job

    path = tmp_path / "render.json"
    job = Job(id="j", kind="render", argv=[], status="running", started_at=0.0)
    job.meta["progress_file"] = str(path)
    assert _render_progress(job).key == "job.render"

    report = progress_writer(path)
    assert report is not None
    report("extract", 0.2, coded(Stage.RENDER_DOWNLOADING, name="IMG_0001.HEIC"))
    report("assembly", 0.3, coded(Stage.RENDER_YEAR_CARD, index=1, count=3))
    progress = _render_progress(job)

    assert (progress.key, progress.params) == ("render.year_card", {"index": "1", "count": "3"})
    assert progress.label == "Year divider 1 of 3"
    assert json.loads(path.read_text())["message"] == "Year divider 1 of 3"
    # The phase before it is history, worded from its own key.
    assert (progress.history[-1].key, progress.history[-1].params) == (
        "render.downloading",
        {"name": "IMG_0001.HEIC"},
    )


def test_the_brief_offers_the_people_with_the_most_pictures_first(tmp_path):
    from types import SimpleNamespace

    from immich_memories.db import open_store
    from immich_memories.people.transfer import import_document
    from immich_memories.web.library import immich_client

    class Library:
        def get_all_people(self):
            return [
                SimpleNamespace(id=i, name=n) for i, n in (("1", "Ana"), ("2", "Zoé"), ("3", "Bo"))
            ]

    config = config_in(tmp_path)
    import_document(
        open_store(config),
        {
            "version": 1,
            "people": [
                {"ids": ["2"], "name": "Zoé", "inferred": {"evidence": {"count": 900}}},
                {"ids": ["3"], "name": "Bo", "inferred": {"evidence": {"count": 40}}},
            ],
        },
        replace=True,
    )
    client = api_client(config)
    # WHY: Immich is the external boundary; the registry holds the scan's count of each face.
    client.app.dependency_overrides[immich_client] = lambda: Library()

    found = client.get("/api/v1/people").json()

    assert [(p["name"], p["pictures"]) for p in found] == [("Zoé", 900), ("Bo", 40), ("Ana", None)]


def test_an_uncounted_store_lists_people_in_the_order_immich_returns_them(tmp_path):
    from types import SimpleNamespace

    from immich_memories.web.library import immich_client

    class Library:
        def get_all_people(self):
            # Immich returns named people most-pictured first.
            return [
                SimpleNamespace(id=str(i), name=n) for i, n in enumerate(("Kim", "Robin", "Alex"))
            ]

    client = api_client(config_in(tmp_path))
    # WHY: Immich is the external boundary; the registry is empty because no scan ever ran.
    client.app.dependency_overrides[immich_client] = lambda: Library()

    assert [p["name"] for p in client.get("/api/v1/people").json()] == ["Kim", "Robin", "Alex"]


def test_two_person_records_with_one_name_are_one_choice_with_their_pictures_added(tmp_path):
    from types import SimpleNamespace

    from immich_memories.db import open_store
    from immich_memories.people.transfer import import_document
    from immich_memories.web.library import immich_client

    class Library:
        def get_all_people(self):
            return [
                SimpleNamespace(id=i, name=n) for i, n in (("1", "Pat"), ("2", "Pat"), ("3", "Bo"))
            ]

    config = config_in(tmp_path)
    import_document(
        open_store(config),
        {
            "version": 1,
            "people": [
                {"ids": ["1"], "name": "Pat", "inferred": {"evidence": {"count": 700}}},
                {"ids": ["2"], "name": "Pat", "inferred": {"evidence": {"count": 20}}},
            ],
        },
        replace=True,
    )
    client = api_client(config)
    # WHY: Immich is the external boundary; the registry holds the scan's count of each face.
    client.app.dependency_overrides[immich_client] = lambda: Library()

    found = client.get("/api/v1/people").json()

    # --person takes a name, so a second pill for the same name picked the same people.
    assert [(p["name"], p["pictures"]) for p in found] == [("Pat", 720), ("Bo", None)]


def test_invalid_job_ids_are_missing_jobs_in_every_endpoint(client):
    for suffix in ("", "/output", "/events"):
        assert client.get(f"/api/v1/jobs/invalid{suffix}").status_code == 404
    assert client.post("/api/v1/jobs/invalid/cancel").status_code == 404
    assert client.get("/api/v1/ask/preview/invalid").status_code == 404


@pytest.mark.parametrize(
    "crafted",
    [
        "..%2F..%2Fetc",
        "%2e%2e%2f%2e%2e%2fetc%2fpasswd",
        "..%5C..%5Cetc",
        "g" * 32,
        "A" * 32,
        "%2Fetc%2Fpasswd",
        "0" * 31 + "%2F",
        "0" * 33,
    ],
)
def test_a_crafted_job_id_never_reaches_the_filesystem(client, tmp_path, crafted):
    outside = tmp_path / "cache" / "secret.json"
    outside.parent.mkdir(parents=True, exist_ok=True)
    outside.write_text("{}")
    for suffix in ("", "/events", "/output"):
        assert client.get(f"/api/v1/jobs/{crafted}{suffix}").status_code == 404
    assert client.post(f"/api/v1/jobs/{crafted}/cancel").status_code == 404
    assert client.get(f"/api/v1/ask/preview/{crafted}").status_code == 404


def test_render_fade_override_is_validated_and_becomes_a_cli_flag():
    import pytest
    from pydantic import ValidationError

    from immich_memories.web.job_routes import RenderOptions

    assert "--fade-color=black" in RenderOptions(fade_color="black").flags()
    assert not any("fade-color" in flag for flag in RenderOptions().flags())
    with pytest.raises(ValidationError):
        RenderOptions(fade_color="blue")


def test_render_title_style_is_validated_and_becomes_a_cli_flag():
    import pytest
    from pydantic import ValidationError

    from immich_memories.web.job_routes import RenderOptions

    assert "--title-style=modern_warm" in RenderOptions(title_style="modern_warm").flags()
    assert not any("title-style" in flag for flag in RenderOptions().flags())
    with pytest.raises(ValidationError):
        RenderOptions(title_style="made_up")


def test_reloaded_progress_keeps_pass_identity_units_and_actual_work_freshness(client, tmp_path):
    from immich_memories.operations.cut_progress import StageUpdate
    from immich_memories.operations.editorial_attempt import EditorialAttempt

    started = client.post("/api/v1/cuts", json={"memory_type": "year_in_review", "year": 2023})
    job_id = started.json()["id"]
    root = tmp_path / "cache" / "editorial-runs" / f"web-{job_id}"

    def shown():
        return client.get(f"/api/v1/jobs/{job_id}").json()["progress"]

    with EditorialAttempt(root, request={"key": "k"}) as attempt:
        attempt.stage(StageUpdate("live_photos.detector_frames", "analysis", 0, 1))
        attempt.stage(StageUpdate("live_photos.detector_frames", "analysis", 1, 1))
        sampled = shown()
        assert sampled["fraction_scope"] == "stage"
        assert sampled["stage_fraction"] == 1
        assert sampled["unit"] == "clips"
        assert sampled["last_completed_at"] is not None

        checking = StageUpdate("live_photos.remote_frames", "analysis", 0, 1)
        attempt.stage(checking)
        active = shown()
        assert active["pass_id"] != sampled["pass_id"]
        assert active["stage_fraction"] == 0
        assert active["stage_remaining_seconds"] is None
        assert active["updated_at"] >= sampled["updated_at"]
        assert active["last_completed_at"] == sampled["last_completed_at"]

        # A repeated heartbeat is not another completed clip or a fresh work event.
        attempt.stage(checking)
        repeated = shown()
        assert {k: v for k, v in repeated.items() if k != "forecast"} == {
            k: v for k, v in active.items() if k != "forecast"
        }

        attempt.stage(StageUpdate("live_photos.remote_frames", "analysis", 1, 1))
        attempt.stage(StageUpdate("live_photos.detector_frames", "analysis", 0, 1))
        repeated = shown()
        assert repeated["pass_id"] not in {sampled["pass_id"], active["pass_id"]}
        assert repeated["stage_remaining_seconds"] is None


def test_an_unreadable_progress_sidecar_does_not_hide_the_terminal_job(client, tmp_path):
    started = client.post(f"/api/v1/runs/{RUN}/renders", json={"music": "none"})
    job_id = started.json()["id"]
    finished = _finished(client, job_id)
    path = Path(finished["meta"]["progress_file"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("[]")
    response = client.get(f"/api/v1/jobs/{job_id}")
    assert response.status_code == 200
    assert response.json()["status"] == "succeeded"


def test_render_can_remove_original_recordings(client):
    started = client.post(f"/api/v1/runs/{RUN}/renders", json={"original_audio": False})
    job = _finished(client, started.json()["id"])
    assert job["status"] == "succeeded"
    assert "--no-original-audio" in json.loads(client.recorded.read_text())


def test_a_render_asks_for_no_upload_only_when_the_client_says_so() -> None:
    from immich_memories.web.job_routes import RenderOptions

    assert "--upload-to-immich" not in RenderOptions().flags()
    assert "--upload-to-immich" in RenderOptions(upload_to_immich=True).flags()
    assert "--no-upload-to-immich" in RenderOptions(upload_to_immich=False).flags()


@pytest.fixture
def failing_client(tmp_path):
    config = config_in(tmp_path)
    fake = tmp_path / "immich-memories-fails"
    fake.write_text(f"#!{sys.executable}\nimport sys\nsys.exit(1)\n")
    fake.chmod(0o755)
    client = api_client(config)
    # WHY: the real CLI child needs Immich; the attempt record below is what it would leave.
    client.app.dependency_overrides[cli_executable] = lambda: str(fake)
    return client


def test_an_empty_cut_tells_the_page_what_dropped_its_pictures(failing_client, tmp_path):
    from immich_memories.operations.editorial_attempt import EditorialAttempt

    started = failing_client.post(
        "/api/v1/cuts", json={"memory_type": "year_in_review", "year": 2023}
    )
    job_id = started.json()["id"]
    root = tmp_path / "cache" / "editorial-runs" / f"web-{job_id}"
    with EditorialAttempt(root, request={"key": "k"}) as attempt:
        attempt.complete(
            selected=0,
            outcome="no_selection",
            admission_drops={
                "found": 24,
                "dropped": [{"kind": "provenance", "count": 20}, {"kind": "date", "count": 4}],
                "fix": "accept_any_provenance",
            },
        )

    job = _finished(failing_client, job_id)

    assert job["status"] == "failed"
    assert job["empty_cut"] == {
        "found": 24,
        "dropped": [{"kind": "provenance", "count": 20}, {"kind": "date", "count": 4}],
        "fix": "accept_any_provenance",
    }


def test_a_cut_that_failed_for_another_reason_carries_no_counts(failing_client):
    started = failing_client.post(
        "/api/v1/cuts", json={"memory_type": "year_in_review", "year": 2023}
    )

    job = _finished(failing_client, started.json()["id"])

    assert job["status"] == "failed"
    assert job["empty_cut"] is None
