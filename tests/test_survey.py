"""The survey invitation: when it shows, what it remembers, and that it never calls out."""

from __future__ import annotations

import socket
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from click.testing import CliRunner

from immich_memories import survey, survey_setup
from immich_memories.survey import SURVEY_BASE_URL, SURVEY_ID, SurveyState
from tests.web_api_fixtures import api_client, config_in


@pytest.fixture(autouse=True)
def _no_network_and_clean_env(monkeypatch):
    """The feature makes no outside call; any attempt fails the test."""

    def refuse(*_args, **_kwargs):
        raise AssertionError("the survey feature must not touch the network")

    # WHY: sockets and httpx are the boundaries an outside call would go through.
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(httpx.Client, "send", refuse)
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.delenv("DO_NOT_TRACK", raising=False)
    monkeypatch.delenv("IMMICH_MEMORIES_NO_SURVEY", raising=False)
    monkeypatch.setattr(survey, "__version__", "1.0.0")


def _config(tmp_path):
    config = config_in(tmp_path)
    config.database.url = f"sqlite:///{tmp_path / 'store.db'}"
    return config


class TestDecision:
    def test_a_fresh_install_is_invited(self):
        assert survey.should_show(SurveyState())

    def test_dismissed_forever_hides_every_survey(self):
        assert not survey.should_show(SurveyState(dismissed_forever=True))

    def test_taking_it_hides_this_survey_only(self, monkeypatch):
        state = SurveyState(seen={SURVEY_ID: "taken"})
        assert not survey.should_show(state)
        monkeypatch.setattr(survey, "SURVEY_ID", "2027-09")
        assert survey.should_show(state)

    def test_later_hides_until_the_version_changes(self, monkeypatch):
        state = SurveyState(seen={SURVEY_ID: "later"}, later_version="1.0.0")
        assert not survey.should_show(state)
        monkeypatch.setattr(survey, "__version__", "1.0.1")
        assert survey.should_show(state)

    @pytest.mark.parametrize("name", ["DO_NOT_TRACK", "IMMICH_MEMORIES_NO_SURVEY"])
    def test_the_env_opt_outs_hide_it_everywhere(self, monkeypatch, name):
        monkeypatch.setenv(name, "1")
        assert not survey.should_show(SurveyState())

    @pytest.mark.parametrize("value", ["0", "", "false"])
    def test_an_env_set_to_off_is_not_an_opt_out(self, monkeypatch, value):
        monkeypatch.setenv("DO_NOT_TRACK", value)
        assert survey.should_show(SurveyState())


@pytest.fixture
def fixed_setup(monkeypatch):
    """Pin the detections so the link is the same on every machine."""
    from immich_memories import survey_setup

    monkeypatch.setattr(survey_setup, "_cores", lambda: "5_8")
    monkeypatch.setattr(survey_setup, "_ram", lambda: "17_32")
    monkeypatch.setattr(survey_setup, "_acceleration", lambda: "none")
    monkeypatch.setattr(survey_setup, "_runs", lambda: "linux")


def test_the_link_carries_the_version_the_surface_and_rough_setup_buckets(fixed_setup, tmp_path):
    config = _config(tmp_path)
    config.tier = "gpu"
    link = survey.survey_link("cli", config)
    parsed = urlparse(link)
    assert link.startswith(f"{SURVEY_BASE_URL}/?")
    assert parse_qs(parsed.query) == {
        "v": ["1.0.0"], "ui": ["cli"], "src": ["app"], "tier": ["gpu"], "music": ["no"],
        "cores": ["5_8"], "gpu": ["none"], "ram": ["17_32"], "runs": ["linux"],
    }  # fmt: skip


def test_without_a_config_the_tier_and_music_are_unknown(fixed_setup):
    query = parse_qs(urlparse(survey.survey_link("gui")).query)
    assert query["tier"] == ["unknown"]
    assert query["music"] == ["unknown"]


def test_a_detection_that_fails_or_hangs_is_unknown_and_does_not_block(monkeypatch, fixed_setup):
    import threading
    import time

    from immich_memories import survey_setup

    def boom():
        raise OSError("no sysctl")

    release = threading.Event()
    monkeypatch.setattr(survey_setup, "_ram", boom)
    monkeypatch.setattr(survey_setup, "_acceleration", lambda: release.wait() or "nvidia")
    monkeypatch.setattr(survey_setup, "DETECTION_SECONDS", 0.2)
    started = time.monotonic()
    params = survey_setup.setup_params(None)
    release.set()
    assert time.monotonic() - started < 1.5
    assert (params["ram"], params["gpu"], params["cores"]) == ("unknown", "unknown", "5_8")


class TestAcceleration:
    """The type of acceleration, read from the app's own detection and never from the network."""

    @staticmethod
    def _detect(monkeypatch, backend, device="", inference=(False, "")):
        from immich_memories.config import compute
        from immich_memories.processing import hardware

        caps = hardware.HWAccelCapabilities(backend=backend, device_name=device)
        # WHY: the encoder probe and the inference probe are the two boundaries (ffmpeg, runtimes).
        monkeypatch.setattr(hardware, "detect_hardware_acceleration", lambda: caps)
        monkeypatch.setattr(compute, "local_inference_acceleration", lambda: inference)

    @pytest.mark.parametrize(
        ("backend", "device", "expected"),
        [
            ("nvidia", "NVIDIA GeForce RTX", "nvidia"),
            ("apple", "Apple M2", "apple"),
            ("qsv", "Intel Quick Sync", "intel"),
            ("rkmpp", "Rockchip MPP", "other"),
            ("vaapi", "Intel iHD driver for Intel(R) Gen Graphics - 23.1", "intel"),
            ("vaapi", "Mesa Gallium driver 24.0 for AMD Radeon Graphics (radeonsi)", "amd"),
            ("vaapi", "VAAPI Device", "other"),
            ("vaapi", "", "other"),
        ],
    )
    def test_the_backend_the_films_render_with(self, monkeypatch, backend, device, expected):
        from immich_memories.processing.hardware import HWAccelBackend

        self._detect(monkeypatch, HWAccelBackend(backend), device)
        assert survey_setup._acceleration() == expected

    @pytest.mark.parametrize(
        ("inference", "expected"),
        [
            ((True, "The local ONNX runtime can allocate on CUDA"), "nvidia"),
            ((True, "The local MLX runtime supports Metal"), "apple"),
            ((True, "This Mac has a Metal GPU"), "apple"),
            ((True, "Something new"), "other"),
            (
                (False, "No supported local GPU runtime or GPU inference service is available"),
                "none",
            ),
        ],
    )
    def test_no_encoder_falls_back_to_the_inference_runtime(self, monkeypatch, inference, expected):
        from immich_memories.processing.hardware import HWAccelBackend

        self._detect(monkeypatch, HWAccelBackend.NONE, inference=inference)
        assert survey_setup._acceleration() == expected

    def test_every_backend_the_detection_can_return_maps_to_a_survey_value(self, monkeypatch):
        from immich_memories.processing.hardware import HWAccelBackend

        allowed = {"apple", "nvidia", "intel", "amd", "other", "none"}
        for backend in HWAccelBackend:
            self._detect(monkeypatch, backend)
            assert survey_setup._acceleration() in allowed, backend


class TestBuckets:
    @pytest.mark.parametrize(
        ("cores", "bucket"),
        [(None, "unknown"), (0, "unknown"), (1, "le4"), (4, "le4"), (5, "5_8"), (8, "5_8"),
         (9, "9_16"), (16, "9_16"), (17, "gt16"), (128, "gt16")],
    )  # fmt: skip
    def test_cpu_cores(self, cores, bucket):
        assert survey_setup.cores_bucket(cores) == bucket

    @pytest.mark.parametrize(
        ("gigabytes", "bucket"),
        [(None, "unknown"), (0.0, "unknown"), (3.9, "le8"), (8.0, "le8"), (8.1, "9_16"),
         (15.6, "9_16"), (16.0, "9_16"), (16.01, "17_32"), (32.0, "17_32"), (32.5, "33_64"),
         (64.0, "33_64"), (64.1, "gt64"), (512.0, "gt64")],
    )  # fmt: skip
    def test_ram(self, gigabytes, bucket):
        assert survey_setup.ram_bucket(gigabytes) == bucket

    @pytest.mark.parametrize(
        ("system", "container", "expected"),
        [("Darwin", False, "macos"), ("Linux", False, "linux"), ("Windows", False, "windows"),
         ("FreeBSD", False, "other"), ("Linux", True, "docker"), ("Darwin", True, "docker")],
    )  # fmt: skip
    def test_runs_on(self, system, container, expected):
        assert survey_setup.runs_on(system, container) == expected


class TestSetupFromConfig:
    def test_the_tier_is_the_resolved_product_tier(self, tmp_path):
        config = _config(tmp_path)
        for tier in ("basic", "gpu", "full"):
            config.tier = tier
            assert survey_setup._tier(config) == tier
        config.tier = "auto"  # not resolved: never guess
        assert survey_setup._tier(config) == "unknown"

    def test_music_is_no_when_generation_is_off(self, tmp_path):
        config = _config(tmp_path)
        config.ace_step.enabled = False
        assert survey_setup.music_generated(config) == "no"

    def test_music_is_yes_for_a_configured_service_without_calling_it(self, tmp_path):
        config = _config(tmp_path)
        config.ace_step.enabled = True
        config.ace_step.mode = "api"
        assert survey_setup.music_generated(config) == "yes"  # sockets are refused in this file

    def test_local_music_needs_an_install_on_disk(self, tmp_path, monkeypatch):
        from immich_memories.audio.generators import (
            ace_step_isolated,
            ace_step_runtime,
            flash_environment,
        )

        config = _config(tmp_path)
        config.ace_step.enabled = True
        config.ace_step.mode = "lib"
        monkeypatch.setattr(flash_environment, "is_ready", lambda: False)
        monkeypatch.setattr(ace_step_isolated, "isolated_python", lambda: None)
        monkeypatch.setattr(ace_step_runtime, "is_ace_step_importable", lambda: False)
        assert survey_setup.music_generated(config) == "no"
        monkeypatch.setattr(flash_environment, "is_ready", lambda: True)
        assert survey_setup.music_generated(config) == "yes"

    def test_every_setup_value_is_a_bucket_never_a_name_or_a_number(self, tmp_path):
        config = _config(tmp_path)
        allowed = {
            "tier": {"basic", "gpu", "full", "unknown"}, "music": {"yes", "no", "unknown"},
            "cores": {"le4", "5_8", "9_16", "gt16", "unknown"}, "gpu": {"apple", "nvidia", "intel", "amd", "other", "none", "unknown"},
            "ram": {"le8", "9_16", "17_32", "33_64", "gt64", "unknown"},
            "runs": {"docker", "macos", "linux", "windows", "other"},
        }  # fmt: skip
        params = survey_setup.setup_params(config)
        assert params.keys() == allowed.keys()
        assert all(params[k] in allowed[k] for k in allowed)


class TestState:
    def test_choices_persist_in_the_store(self, tmp_path):
        config = _config(tmp_path)
        assert survey.load_state(config) == SurveyState()

        survey.record_choice(config, "later")
        assert survey.load_state(config) == SurveyState(
            seen={SURVEY_ID: "later"}, later_version="1.0.0"
        )

        survey.record_choice(config, "taken")
        assert survey.load_state(config).seen == {SURVEY_ID: "taken"}

        survey.record_choice(config, "never")
        assert survey.load_state(config).dismissed_forever is True
        assert not survey.should_show(survey.load_state(config))


class TestInvitationAtStart:
    """Asked before an ordinary command runs, once per version, only of a person at a terminal."""

    @pytest.fixture
    def terminal(self, monkeypatch):
        """CliRunner's streams are never TTYs; each one can be made one by name."""
        from click import testing

        ttys = {"<stdin>": True, "<stdout>": True}
        # WHY: the CLI asks the process's own streams whether a person is at a terminal.
        monkeypatch.setattr(
            testing._NamedTextIOWrapper, "isatty", lambda self: ttys.get(self.name, False)
        )
        return ttys

    @pytest.fixture
    def opened(self, monkeypatch):
        import webbrowser

        urls: list[str] = []
        # WHY: the browser is the one outside effect, and only "y" may cause it.
        monkeypatch.setattr(webbrowser, "open", lambda url, *_a, **_k: urls.append(url) or True)
        return urls

    def _run(self, tmp_path, args=("version",), answer=""):
        from immich_memories.cli import main

        config = _config(tmp_path)
        runner = CliRunner()
        # WHY: init_config_dir and get_config would touch the real home; the config points at tmp_path.
        with (
            patch("immich_memories.cli.init_config_dir"),
            patch("immich_memories.cli.get_config", return_value=config),
        ):
            result = runner.invoke(main, list(args), input=answer)
        return result, config

    def test_it_asks_before_an_ordinary_command_which_then_runs(self, tmp_path, terminal, opened):
        result, config = self._run(tmp_path, answer="l\n")
        assert result.exit_code == 0, result.output
        out = " ".join(result.output.split())
        assert "no telemetry" in out
        assert "[y] yes, open it [l] later (asks again after the next update) [n] never" in out
        assert out.index("no telemetry") < out.index("immich-memories ")
        assert opened == []
        assert survey.load_state(config).seen == {SURVEY_ID: "later"}

    def test_yes_opens_the_link_records_taken_and_the_command_runs(
        self, tmp_path, terminal, opened
    ):
        result, config = self._run(tmp_path, answer="y\n")
        assert result.exit_code == 0, result.output
        assert len(opened) == 1
        assert opened[0].startswith(f"{SURVEY_BASE_URL}/?v=1.0.0&ui=cli&src=app&tier=")
        assert opened[0] in result.output
        assert survey.load_state(config).seen == {SURVEY_ID: "taken"}
        assert "Film music" in result.output

    def test_never_dismisses_forever(self, tmp_path, terminal, opened):
        result, config = self._run(tmp_path, answer="n\n")
        assert result.exit_code == 0, result.output
        assert survey.load_state(config).dismissed_forever is True
        assert opened == []

    @pytest.mark.parametrize("answer", ["\n", ""])
    def test_enter_or_end_of_input_counts_as_later_and_the_command_runs(
        self, tmp_path, terminal, opened, answer
    ):
        result, config = self._run(tmp_path, answer=answer)
        assert result.exit_code == 0, result.output
        assert survey.load_state(config).seen == {SURVEY_ID: "later"}
        assert "Film music" in result.output
        assert opened == []

    def test_ctrl_c_at_the_prompt_counts_as_later_and_the_command_runs(
        self, tmp_path, terminal, monkeypatch
    ):
        import click

        def interrupted(*_a, **_k):
            raise click.Abort

        monkeypatch.setattr(click, "prompt", interrupted)
        result, config = self._run(tmp_path)
        assert result.exit_code == 0, result.output
        assert survey.load_state(config).seen == {SURVEY_ID: "later"}
        assert "Film music" in result.output

    def test_later_is_quiet_until_the_version_changes(self, tmp_path, terminal, monkeypatch):
        self._run(tmp_path, answer="l\n")
        again, _ = self._run(tmp_path)
        assert "no telemetry" not in again.output

        monkeypatch.setattr(survey, "__version__", "1.0.1")
        later, _ = self._run(tmp_path, answer="l\n")
        assert "no telemetry" in later.output

    @pytest.mark.parametrize("answer", ["y\n", "n\n"])
    def test_taken_or_dismissed_is_never_asked_again(self, tmp_path, terminal, opened, answer):
        self._run(tmp_path, answer=answer)
        again, _ = self._run(tmp_path)
        assert "no telemetry" not in again.output

    @pytest.mark.parametrize("which", ["<stdin>", "<stdout>"])
    def test_nothing_without_a_terminal_on_both_ends(self, tmp_path, terminal, which):
        terminal[which] = False
        result, config = self._run(tmp_path)
        assert result.exit_code == 0, result.output
        assert "no telemetry" not in result.output
        assert survey.load_state(config) == SurveyState()

    @pytest.mark.parametrize(
        "args",
        [
            ["survey", "--status"],
            ["ui", "--help"],
            ["version", "--help"],
            ["--version"],
            ["auto", "suggest", "--help"],
            ["generate", "--source", "auto", "--help"],
            ["generate", "--source=scheduled", "--year", "2024", "--dry-run"],
            ["generate", "--automation-attempt-id", "x", "--source", "auto"],
            ["runs", "--json"],
            ["generate", "--quiet", "--help"],
        ],
    )
    def test_nothing_before_survey_ui_help_version_automation_or_machine_output(
        self, tmp_path, terminal, args
    ):
        result, config = self._run(tmp_path, args)
        assert "no telemetry" not in result.output
        assert survey.load_state(config) == SurveyState()

    @pytest.mark.parametrize(
        ("name", "value"),
        [("CI", "true"), ("CI", "1"), ("DO_NOT_TRACK", "1"), ("IMMICH_MEMORIES_NO_SURVEY", "1")],
    )
    def test_ci_and_the_opt_outs_stay_silent(self, tmp_path, terminal, monkeypatch, name, value):
        monkeypatch.setenv(name, value)
        result, _ = self._run(tmp_path)
        assert "no telemetry" not in result.output

    def test_an_unreadable_store_skips_silently_and_the_command_runs(
        self, tmp_path, terminal, monkeypatch
    ):
        from sqlalchemy.exc import OperationalError

        def broken(_config):
            raise OperationalError("select", {}, Exception("locked"))

        monkeypatch.setattr(survey, "load_state", broken)
        result, _ = self._run(tmp_path)
        assert result.exit_code == 0, result.output
        assert "no telemetry" not in result.output
        assert "Film music" in result.output


class TestSurveyCommand:
    def _run(self, *args):
        from immich_memories.cli import main

        return CliRunner().invoke(main, ["survey", *args])

    @pytest.mark.feature("survey.command")
    def test_it_prints_the_explanation_and_the_link_and_goes_nowhere(self, monkeypatch):
        import webbrowser

        monkeypatch.setattr(webbrowser, "open", lambda *_: pytest.fail("opened without --open"))
        result = self._run()
        assert result.exit_code == 0, result.output
        assert "No email, no name, your IP isn't stored" in " ".join(result.output.split())
        assert f"{SURVEY_BASE_URL}/?v=1.0.0&ui=cli&src=app&tier=" in result.output

    @pytest.mark.feature("survey.command")
    def test_open_opens_the_link_and_marks_it_taken(self, monkeypatch):
        import webbrowser

        opened: list[str] = []
        monkeypatch.setattr(webbrowser, "open", lambda url, *_a, **_k: opened.append(url) or True)
        result = self._run("--open")
        assert result.exit_code == 0, result.output
        assert len(opened) == 1
        assert opened[0].startswith(f"{SURVEY_BASE_URL}/?v=1.0.0&ui=cli&src=app&tier=")
        assert "taken" in self._run("--status").output

    @pytest.mark.feature("survey.command")
    def test_never_stops_every_invitation_and_status_says_so(self):
        result = self._run("--never")
        assert result.exit_code == 0, result.output
        assert "won't ask again" in result.output
        assert "never ask again" in self._run("--status").output.lower()

    def test_status_names_an_env_opt_out(self, monkeypatch):
        monkeypatch.setenv("DO_NOT_TRACK", "1")
        assert "DO_NOT_TRACK" in self._run("--status").output

    @pytest.mark.feature("survey.command")
    def test_status_on_a_fresh_install_says_it_would_ask(self):
        out = self._run("--status").output
        assert "not asked yet" in out.lower()


class TestWebRoutes:
    def test_a_fresh_install_shows_the_banner_with_a_gui_link(self, tmp_path):
        body = api_client(_config(tmp_path)).get("/api/v1/survey").json()
        assert body["show"] is True
        assert body["url"].startswith(f"{SURVEY_BASE_URL}/?v=1.0.0&ui=gui&src=app&tier=")

    @pytest.mark.parametrize("choice", ["taken", "later", "never"])
    def test_each_choice_hides_the_banner_and_the_choice_is_kept(self, tmp_path, choice):
        config = _config(tmp_path)
        client = api_client(config)
        sent = client.post("/api/v1/survey/choice", json={"choice": choice})
        assert sent.status_code == 200
        assert sent.json()["show"] is False
        # a new client over the same store: it was saved, not held in memory
        assert api_client(config).get("/api/v1/survey").json()["show"] is False

    def test_later_comes_back_after_an_update(self, tmp_path, monkeypatch):
        client = api_client(_config(tmp_path))
        client.post("/api/v1/survey/choice", json={"choice": "later"})
        monkeypatch.setattr(survey, "__version__", "1.0.1")
        assert client.get("/api/v1/survey").json()["show"] is True

    def test_an_opt_out_hides_it(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DO_NOT_TRACK", "1")
        assert api_client(_config(tmp_path)).get("/api/v1/survey").json()["show"] is False

    def test_an_unknown_choice_is_refused(self, tmp_path):
        client = api_client(_config(tmp_path))
        assert client.post("/api/v1/survey/choice", json={"choice": "spam"}).status_code == 422
