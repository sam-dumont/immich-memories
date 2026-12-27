"""ACE Music V1 Flash makes the film music: its request, its worker and its environment."""

from __future__ import annotations

import json
import subprocess
import sys
import types
from pathlib import Path

import pytest

from immich_memories.audio.generators import flash_environment
from immich_memories.audio.generators.ace_step_model_choice import HostMemory, flash_plan
from immich_memories.audio.generators.base import GenerationRequest
from immich_memories.audio.generators.factory import create_generator
from immich_memories.audio.generators.flash_backend import FlashBackend, worker_request

MAC = HostMemory(unified_gib=128.0, chip="Apple M5 Max")
SMALL_MAC = HostMemory(unified_gib=16.0, chip="Apple M2")
SMALL_CARD = HostMemory(gpu_gib=6.0, compute_cap=7.5, host_ram_gib=32.0)
BIG_CARD = HostMemory(gpu_gib=24.0, compute_cap=8.6, host_ram_gib=64.0)


def _request(tmp_path, **kwargs) -> GenerationRequest:
    return GenerationRequest(
        prompt="calm", duration_seconds=60, output_dir=tmp_path, seed=7, **kwargs
    )


def test_the_worker_is_told_the_films_caption_key_meter_seed_and_the_moods_tempo_band(tmp_path):
    payload, caption = worker_request(
        _request(tmp_path), Path("/models"), flash_plan(MAC), tmp_path / "t.wav"
    )

    assert payload["caption"] == caption.caption
    assert payload["timesignature"] == "4"
    assert payload["seed"] == 7
    assert payload["duration"] == 60.0
    assert payload["bpm_band"] == [50, 100]
    assert payload["models"] == "/models"
    assert "bpm" not in caption.caption.lower()


def test_each_take_of_a_film_steps_its_seed(tmp_path):
    payload, _ = worker_request(
        _request(tmp_path, variation_index=2), Path("/m"), flash_plan(MAC), tmp_path / "t.wav"
    )

    assert payload["seed"] == 9


def test_flash_spells_flats_with_the_flat_sign(tmp_path):
    from immich_memories.audio.generators.flash_backend import _flash_key

    assert _flash_key("Bb major") == "B♭ major"
    assert _flash_key("G minor") == "G minor"


@pytest.mark.parametrize(
    ("host", "staged"),
    [(MAC, False), (BIG_CARD, True), (SMALL_CARD, True), (SMALL_MAC, True)],
)
def test_a_host_runs_staged_where_flashs_own_table_stages_it(tmp_path, host, staged):
    payload, _ = worker_request(
        _request(tmp_path), Path("/m"), flash_plan(host), tmp_path / "t.wav"
    )

    assert payload["staged"] is staged


async def test_a_take_comes_back_as_the_worker_wrote_it(tmp_path, monkeypatch):
    monkeypatch.setattr(flash_environment, "flash_python", lambda: tmp_path / "python")
    # WHY: the host's own memory is not under test.
    monkeypatch.setattr("immich_memories.audio.generators.flash_backend.measure_host", lambda: MAC)
    seen = {}

    def run(command, *, input, env, **kwargs):
        seen["command"], seen["env"] = command, env
        payload = json.loads(input)
        Path(payload["output"]).write_bytes(b"RIFF")
        Path(command[-1]).write_text(
            json.dumps(
                {
                    "audio_path": payload["output"],
                    "seconds": 60.0,
                    "planned_bpm": 167.0,
                    "bpm": 100,
                    "planned_caption": "a piano",
                    "wall_seconds": 30.0,
                    "abc": "X:1\nK:C\nz32|\n",
                }
            )
        )
        return types.SimpleNamespace(returncode=0, stderr="")

    # WHY: the worker process loads 10 GB of weights and runs the model.
    monkeypatch.setattr(subprocess, "run", run)

    result = await FlashBackend().generate(_request(tmp_path))

    assert result.backend_name == "ACE Music V1 Flash (streamed)"
    assert result.audio_path.name == "flash_v0.wav"
    assert result.metadata["bpm"] == 100 and result.metadata["planned_bpm"] == 167.0
    assert result.metadata["mode"] == "lib"
    assert result.metadata["score_path"] == tmp_path / "flash_v0.abc"
    assert (tmp_path / "flash_v0.abc").read_text() == "X:1\nK:C\nz32|\n"
    # The worker runs isolated from the app's own import path and never reaches the network.
    assert seen["command"][1] == "-I"
    assert seen["env"]["HF_HUB_OFFLINE"] == "1"


async def test_generating_without_the_flash_environment_says_how_to_install_it(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(flash_environment, "flash_python", lambda: None)

    with pytest.raises(RuntimeError, match="install"):
        await FlashBackend().generate(_request(tmp_path))


async def test_flash_is_available_only_with_its_environment_and_weights(tmp_path, monkeypatch):
    monkeypatch.setenv("ACEMUSIC_MODELS_DIR", str(tmp_path))
    monkeypatch.setattr(flash_environment, "flash_python", lambda: tmp_path / "python")
    assert not await FlashBackend(plan=flash_plan(MAC)).is_available()

    for folder, config in [("dit", "config.json"), ("decoder", "config.json")]:
        (tmp_path / folder).mkdir()
        (tmp_path / folder / config).write_text("{}")
    assert not await FlashBackend(plan=flash_plan(MAC)).is_available()

    (tmp_path / "lm-mlx-4bit").mkdir()
    (tmp_path / "lm-mlx-4bit" / "config.json").write_text("{}")
    assert await FlashBackend(plan=flash_plan(MAC)).is_available()


def test_the_models_folder_is_the_environment_variable_else_flashs_own_default(
    tmp_path, monkeypatch
):
    monkeypatch.delenv("ACEMUSIC_MODELS_DIR", raising=False)
    assert flash_environment.models_dir() == flash_environment.DEFAULT_MODELS_DIR
    monkeypatch.setenv("ACEMUSIC_MODELS_DIR", str(tmp_path))
    assert flash_environment.models_dir() == tmp_path


def test_discovery_finds_the_checkouts_sibling_environment_and_avoids_recursing(
    tmp_path, monkeypatch
):
    python = tmp_path / ".venv-flash" / "bin" / "python"
    monkeypatch.setattr(sys, "prefix", str(tmp_path / ".venv"))
    assert flash_environment.flash_python() is None
    python.parent.mkdir(parents=True)
    python.touch()
    assert flash_environment.flash_python() == python
    monkeypatch.setattr(sys, "prefix", str(python.parent.parent))
    assert flash_environment.flash_python() is None


def test_the_factory_builds_flash():
    assert isinstance(create_generator("flash"), FlashBackend)


def test_the_attribution_names_ace_music_and_links_its_site():
    assert flash_environment.ATTRIBUTION_TEXT == "ACE Music (https://acemusic.ai)"
