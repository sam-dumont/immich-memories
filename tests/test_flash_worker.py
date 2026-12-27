"""The worker plans first, moves the tempo into the mood's band, then makes the song."""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import numpy as np
import pytest

from immich_memories.audio.generators import flash_worker


class _FakeSession:
    def __init__(self, root, options):
        self.options = options
        self.directory = root
        self.pcm = root / "audio.f32"
        self.state: dict | None = None
        self.events: list = []
        self.status = "created"


class _FakePipeline:
    """Stands in for Flash's pipeline: the plan pass answers `planned`, the song pass is audio."""

    planned = 167.0
    sessions: list[_FakeSession] = []

    def __init__(self, commands, logs, *, staged, quiet):
        self.staged = staged

    def run(self, session):
        type(self).sessions.append(session)
        session.state = {"metadata": {"bpm": self.planned, "caption": "planned words"}}
        session.status = "complete"

    def close(self):
        pass


@pytest.fixture
def flash(monkeypatch):
    """A fake `acemusic` package: the real one needs 10 GB of weights and a GPU."""
    _FakePipeline.sessions = []
    modules = {
        "acemusic": types.ModuleType("acemusic"),
        "acemusic.audio_output": types.SimpleNamespace(
            committed_pcm=lambda _path: np.zeros((48000 * 2, 2), dtype="float32"),
            write_wav=lambda _audio, path: Path(path).write_bytes(b"RIFF"),
        ),
        "acemusic.backend": types.SimpleNamespace(
            add_model_arguments=_add_model_arguments,
            worker_commands=lambda args: {"models": args.models},
        ),
        "acemusic.options": types.SimpleNamespace(validate_options=lambda values: dict(values)),
        "acemusic.pipeline": types.SimpleNamespace(Pipeline=_FakePipeline),
        "acemusic.session": types.SimpleNamespace(Session=_FakeSession),
        "acemusic.timeline": types.SimpleNamespace(SAMPLE_RATE=48000),
    }
    for name, module in modules.items():
        monkeypatch.setitem(sys.modules, name, module)
    return _FakePipeline


def _add_model_arguments(parser):
    parser.add_argument("--models")
    parser.add_argument("--staged", action="store_true")
    parser.add_argument("--bits", type=int)
    parser.add_argument("--lm-backend")
    parser.add_argument("--target")


def _request(tmp_path, band=(50, 100)) -> dict:
    return {
        "models": "/models",
        "staged": False,
        "bits": 4,
        "runtime": "mlx",
        "language_model": "lm-mlx-4bit",
        "env": {},
        "caption": "solo piano, serene",
        "keyscale": "G major",
        "timesignature": "4",
        "duration": 20,
        "seed": 5,
        "bpm_band": list(band),
        "output": str(tmp_path / "out.wav"),
    }


def test_a_tempo_far_above_the_band_is_pinned_to_its_top(flash, tmp_path):
    result = flash_worker.generate(_request(tmp_path))

    plan, song = flash.sessions
    assert plan.options["music"] is False and "bpm" not in plan.options
    assert song.options["music"] is True and song.options["bpm"] == 100
    assert (result["planned_bpm"], result["bpm"]) == (167.0, 100)


def test_a_tempo_inside_the_band_is_pinned_as_flash_planned_it(flash, tmp_path, monkeypatch):
    monkeypatch.setattr(flash, "planned", 84.0)

    result = flash_worker.generate(_request(tmp_path))

    assert flash.sessions[1].options["bpm"] == 84
    assert result["bpm"] == 84


def test_the_song_keeps_the_films_key_meter_and_one_seed_with_the_plan(flash, tmp_path):
    flash_worker.generate(_request(tmp_path))

    for session in flash.sessions:
        assert session.options["keyscale"] == "G major"
        assert session.options["timesignature"] == "4"
        assert session.options["seed"] == 5
        assert session.options["lyrics"] == ""


def test_a_film_without_a_seed_still_gives_the_plan_and_the_song_one_seed(flash, tmp_path):
    flash_worker.generate({**_request(tmp_path), "seed": None})

    seeds = {session.options["seed"] for session in flash.sessions}
    assert len(seeds) == 1 and None not in seeds


def test_the_audio_is_written_and_its_length_reported(flash, tmp_path):
    result = flash_worker.generate(_request(tmp_path))

    assert Path(result["audio_path"]).read_bytes() == b"RIFF"
    assert result["seconds"] == 2.0


def test_a_failed_plan_stops_before_any_music(flash, tmp_path, monkeypatch):
    def failing(self, session):
        session.status = "failed"
        session.events.append({"event": "error", "message": "out of memory"})

    monkeypatch.setattr(flash, "run", failing)

    with pytest.raises(RuntimeError, match="out of memory"):
        flash_worker.generate(_request(tmp_path))


def test_the_script_writes_its_answer_where_it_is_told(flash, tmp_path, monkeypatch):
    import runpy

    result_path = tmp_path / "result.json"
    monkeypatch.setattr(sys, "argv", ["flash_worker.py", str(result_path)])
    monkeypatch.setattr(sys, "stdin", __import__("io").StringIO(json.dumps(_request(tmp_path))))

    runpy.run_path(flash_worker.__file__, run_name="__main__")

    assert json.loads(result_path.read_text())["bpm"] == 100


def _fake_venv(tmp_path: Path, *, wrapper: bool) -> str:
    bin_dir = tmp_path / "venv" / "bin"
    bin_dir.mkdir(parents=True)
    if wrapper:
        (bin_dir / "cc").write_text("#!/bin/sh\n")
    return str(bin_dir / "python")


def _only_on_path(monkeypatch, *names):
    monkeypatch.setattr(
        flash_worker.shutil, "which", lambda n: f"/usr/bin/{n}" if n in names else None
    )


def test_triton_gets_the_zig_wrapper_when_only_cc_is_on_path(tmp_path, monkeypatch):
    # WHY: Triton looks at $CC, then gcc, then clang, and never `cc`. A host with a bare `cc`
    # still died with "Failed to find C compiler" until CC pointed at the wrapper in Flash's venv.
    monkeypatch.delenv("CC", raising=False)
    _only_on_path(monkeypatch, "cc")
    monkeypatch.setattr(sys, "executable", _fake_venv(tmp_path, wrapper=True))

    flash_worker._use_a_c_compiler()

    assert flash_worker.os.environ["CC"] == str(tmp_path / "venv" / "bin" / "cc")


def test_triton_gets_the_zig_wrapper_when_the_host_has_no_c_compiler(tmp_path, monkeypatch):
    monkeypatch.delenv("CC", raising=False)
    _only_on_path(monkeypatch)
    monkeypatch.setattr(sys, "executable", _fake_venv(tmp_path, wrapper=True))

    flash_worker._use_a_c_compiler()

    assert flash_worker.os.environ["CC"] == str(tmp_path / "venv" / "bin" / "cc")


@pytest.mark.parametrize(
    "on_path,preset", [(("gcc",), None), (("clang",), None), (("cc",), "/opt/my-cc")]
)
def test_a_gcc_or_clang_or_a_set_cc_is_left_alone(tmp_path, monkeypatch, on_path, preset):
    monkeypatch.delenv("CC", raising=False)
    if preset:
        monkeypatch.setenv("CC", preset)
    _only_on_path(monkeypatch, *on_path)
    monkeypatch.setattr(sys, "executable", _fake_venv(tmp_path, wrapper=True))

    flash_worker._use_a_c_compiler()

    assert flash_worker.os.environ.get("CC") == preset


def test_no_wrapper_means_cc_stays_unset(tmp_path, monkeypatch):
    monkeypatch.delenv("CC", raising=False)
    _only_on_path(monkeypatch)
    monkeypatch.setattr(sys, "executable", _fake_venv(tmp_path, wrapper=False))

    flash_worker._use_a_c_compiler()

    assert "CC" not in flash_worker.os.environ


def test_the_song_is_asked_for_its_score_and_the_plan_pass_is_not(flash, tmp_path):
    flash_worker.generate(_request(tmp_path))

    plan, song = flash.sessions
    assert plan.options["abc"] is False
    assert song.options["abc"] is True


def test_the_score_flash_wrote_comes_back_with_the_take(flash, tmp_path, monkeypatch):
    def run(self, session):
        type(self).sessions.append(session)
        session.state = {"metadata": {"bpm": 84.0}, "abc": "X:1\nK:C\nz32|\n"}
        session.status = "complete"

    monkeypatch.setattr(flash, "run", run)

    assert flash_worker.generate(_request(tmp_path))["abc"] == "X:1\nK:C\nz32|\n"


def test_a_score_pass_writes_no_music_and_a_given_score_needs_no_plan(flash, tmp_path):
    flash_worker.generate({**_request(tmp_path), "score_only": True})

    plan, score = flash.sessions
    assert score.options["music"] is False and score.options["abc"] is True
    assert score.options["bpm"] == 100

    flash.sessions.clear()
    result = flash_worker.generate({**_request(tmp_path), "bpm": 96, "score": "K:C\nz4|\n"})

    (song,) = flash.sessions
    assert (song.options["score"], song.options["bpm"]) == ("K:C\nz4|\n", 96)
    assert result["bpm"] == 96
