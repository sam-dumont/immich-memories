"""Music steps down a ladder with the hardware, and a failed take falls one rung, never the film."""

from __future__ import annotations

import json
import logging
import subprocess
import types
from pathlib import Path
from typing import Any

import pytest

from immich_memories.audio.generators import flash_environment
from immich_memories.audio.generators.ace_step_model_choice import HostMemory, flash_rungs
from immich_memories.audio.generators.ace_step_music_path import (
    decide_music_path,
    ladder_text,
)
from immich_memories.audio.generators.base import (
    GenerationRequest,
    GenerationResult,
    MusicGenerator,
)
from immich_memories.audio.generators.flash_backend import FlashBackend, worker_failure
from immich_memories.audio.music_generator_models import VideoTimeline
from immich_memories.audio.music_pipeline import MusicPipeline
from tests.generated_audio_fixtures import write_audio

PASCAL = HostMemory(gpu_gib=11.0, compute_cap=6.1, host_ram_gib=32.0)
BIG_MAC = HostMemory(unified_gib=128.0, chip="Apple M5 Max")
BIG_MAC_WITH_XL = BIG_MAC


class _Xl(MusicGenerator):
    """ACE-Step XL stands in as a backend that makes audible audio."""

    def __init__(self, path: Path):
        self.path, self.calls = path, 0

    @property
    def name(self) -> str:
        return "ACE-Step XL"

    async def is_available(self) -> bool:
        return True

    async def generate(
        self, request: GenerationRequest, progress_callback: Any | None = None
    ) -> GenerationResult:
        self.calls += 1
        return GenerationResult(audio_path=self.path, prompt=self.name, backend_name=self.name)


def _models(tmp_path, monkeypatch, *folders: str) -> None:
    for name in ("dit", "decoder", *folders):
        (tmp_path / "models" / name).mkdir(parents=True)
        (tmp_path / "models" / name / "config.json").write_text("{}")
    monkeypatch.setenv("ACEMUSIC_MODELS_DIR", str(tmp_path / "models"))
    monkeypatch.setattr(flash_environment, "flash_python", lambda: tmp_path / "python")


def _worker(monkeypatch, behaviour: dict[str, str]):
    """Replace the worker process: what each rung's folder does, keyed by language model."""
    calls: list[str] = []
    real = subprocess.run

    def run(command, *args, input=None, env=None, **kwargs):
        if command[1:2] != ["-I"]:
            return real(command, *args, input=input, env=env, **kwargs)
        payload = json.loads(input)
        rung = payload["language_model"]
        calls.append(rung)
        mode = behaviour.get(rung, "ok")
        if mode == "timeout":
            raise subprocess.TimeoutExpired(command, 1)
        if mode == "oom":
            return types.SimpleNamespace(
                returncode=1, stderr="torch.OutOfMemoryError: CUDA out of memory"
            )
        if mode == "cuda":
            return types.SimpleNamespace(returncode=1, stderr="CUDA error: no kernel image")
        if mode == "killed":
            return types.SimpleNamespace(returncode=-9, stderr="")
        if mode == "crash":
            return types.SimpleNamespace(returncode=3, stderr="Traceback ...")
        if mode == "nan":
            write_audio(Path(payload["output"]), float("nan"))
        else:
            write_audio(Path(payload["output"]), 0.2)
        Path(command[-1]).write_text(
            json.dumps(
                {
                    "audio_path": payload["output"],
                    "seconds": 1.0,
                    "planned_bpm": 90.0,
                    "bpm": 90,
                    "planned_caption": "a piano",
                    "wall_seconds": 1.0,
                }
            )
        )
        return types.SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(subprocess, "run", run)
    return calls


def _ladder(host: HostMemory, tmp_path) -> list[MusicGenerator]:
    return [FlashBackend(plan=plan) for plan in flash_rungs(host)] + [_Xl(tmp_path / "xl.wav")]


async def _film(generators, tmp_path):
    return await MusicPipeline(generators).generate_music_for_video(
        VideoTimeline(), tmp_path / "out", num_versions=1
    )


@pytest.fixture
def pascal_ladder(tmp_path, monkeypatch):
    _models(tmp_path, monkeypatch, "lm", "lm-int4")
    write_audio(tmp_path / "xl.wav", 0.2)
    return _ladder(PASCAL, tmp_path)


async def test_a_take_that_works_on_the_first_rung_never_touches_the_others(
    tmp_path, monkeypatch, pascal_ladder
):
    calls = _worker(monkeypatch, {})

    result = await _film(pascal_ladder, tmp_path)

    assert calls == ["lm"] and result.versions
    assert pascal_ladder[-1].calls == 0


@pytest.mark.parametrize(
    ("failure", "logged"),
    [
        ("oom", "out of memory"),
        ("cuda", "CUDA error"),
        ("killed", "killed"),
        ("crash", "status 3"),
        ("timeout", "timed out"),
        ("nan", "silent or near-silent"),
    ],
)
async def test_a_take_failing_on_the_first_rung_is_retried_once_on_the_lighter_one(
    tmp_path, monkeypatch, pascal_ladder, caplog, failure, logged
):
    caplog.set_level(logging.INFO)
    calls = _worker(monkeypatch, {"lm": failure})

    result = await _film(pascal_ladder, tmp_path)

    assert calls == ["lm", "lm-int4"]
    assert result.versions
    assert logged in caplog.text
    assert "ACE Music V1 Flash (staged, low memory)" in caplog.text
    assert pascal_ladder[-1].calls == 0


async def test_when_both_flash_rungs_fail_xl_makes_the_music(
    tmp_path, monkeypatch, pascal_ladder, caplog
):
    caplog.set_level(logging.INFO)
    calls = _worker(monkeypatch, {"lm": "oom", "lm-int4": "killed"})

    result = await _film(pascal_ladder, tmp_path)

    assert calls == ["lm", "lm-int4"]
    assert pascal_ladder[-1].calls == 1 and result.versions[0].prompt == "ACE-Step XL"
    assert caplog.text.count("trying next backend") == 2


async def test_when_every_rung_fails_the_pipeline_raises_so_the_film_plays_the_library(
    tmp_path, monkeypatch
):
    _models(tmp_path, monkeypatch, "lm", "lm-int4")
    _worker(monkeypatch, {"lm": "oom", "lm-int4": "oom"})

    with pytest.raises(RuntimeError, match="All music generation backends failed"):
        await _film([FlashBackend(plan=p) for p in flash_rungs(PASCAL)], tmp_path)


async def test_a_rung_whose_model_is_not_installed_is_skipped_not_failed(tmp_path, monkeypatch):
    _models(tmp_path, monkeypatch, "lm")
    write_audio(tmp_path / "xl.wav", 0.2)
    ladder = _ladder(PASCAL, tmp_path)
    calls = _worker(monkeypatch, {"lm": "oom"})

    await _film(ladder, tmp_path)

    assert calls == ["lm"] and ladder[-1].calls == 1


async def test_a_streaming_mac_falls_back_to_staged(tmp_path, monkeypatch):
    _models(tmp_path, monkeypatch, "lm-mlx-4bit")
    seen: list[bool] = []

    real = subprocess.run

    def run(command, *args, input=None, env=None, **kwargs):
        if command[1:2] != ["-I"]:
            return real(command, *args, input=input, env=env, **kwargs)
        payload = json.loads(input)
        seen.append(payload["staged"])
        if payload["staged"] is False:
            return types.SimpleNamespace(returncode=1, stderr="out of memory")
        write_audio(Path(payload["output"]), 0.2)
        Path(command[-1]).write_text(
            json.dumps(
                {
                    "audio_path": payload["output"],
                    "seconds": 1.0,
                    "planned_bpm": 90.0,
                    "bpm": 90,
                    "planned_caption": "x",
                    "wall_seconds": 1.0,
                }
            )
        )
        return types.SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(subprocess, "run", run)

    result = await _film([FlashBackend(plan=p) for p in flash_rungs(BIG_MAC)], tmp_path)

    assert seen == [False, True] and result.versions


@pytest.mark.parametrize(
    ("stderr", "code", "reason"),
    [
        ("torch.cuda.OutOfMemoryError", 1, "out of memory"),
        ("RuntimeError: non-finite latent or PCM", 1, "non-finite audio"),
        ("", -9, "worker killed (out of host memory?)"),
        ("", 137, "worker killed (out of host memory?)"),
        ("boom", 2, "worker exited with status 2"),
    ],
)
def test_a_dead_worker_is_described_without_its_raw_output(stderr, code, reason):
    assert worker_failure(code, stderr) == reason


@pytest.mark.parametrize(
    ("host", "flash", "xl", "starts_at"),
    [
        (BIG_MAC, True, True, "Flash streamed -> Flash staged -> ACE-Step XL -> bundled library"),
        (PASCAL, True, False, "Flash staged -> Flash staged, low memory -> bundled library"),
        (HostMemory(unified_gib=8.0), True, False, "bundled library"),
        (HostMemory(), True, False, "bundled library"),
    ],
)
def test_the_ladder_a_host_starts_on_runs_from_its_best_rung_to_the_library(
    host, flash, xl, starts_at
):
    path = decide_music_path(
        mode="lib",
        configured="auto",
        host=host,
        server_model=None,
        flash_installed=flash,
        xl_installed=xl or host is BIG_MAC,
    )

    assert ladder_text(path) == starts_at


def test_without_flash_installed_a_host_keeps_todays_rule_of_xl_or_the_library():
    path = decide_music_path(
        mode="lib", configured="auto", host=BIG_MAC, server_model=None, flash_installed=False
    )

    assert path.generate and path.engine == "ace_step" and path.rungs == ()
    assert not decide_music_path(
        mode="lib", configured="auto", host=PASCAL, server_model=None, flash_installed=False
    ).generate
