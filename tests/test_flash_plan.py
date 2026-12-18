"""How Flash runs on a host: Mac from Flash's own table, NVIDIA from what ran on real cards."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from immich_memories.audio.generators import flash_plan as plan_module
from immich_memories.audio.generators.ace_step_model_choice import (
    HostMemory,
    flash_fits,
    flash_plan,
    flash_rungs,
)
from immich_memories.audio.generators.flash_plan import plan_for_apple, plan_for_gpu, rungs


def test_an_8_gb_pascal_card_runs_the_int4_model_staged_on_the_old_torch():
    plan = plan_for_gpu(8.0, 6.1, 31.0)

    assert plan.runtime == "nanovllm" and plan.staged and plan.bits is None
    assert plan.language_model_folder == "lm-int4"
    assert plan.env == {
        "ACEMUSIC_LOW_VRAM": "1",
        "ACEMUSIC_SPLIT_VOCAB": "1",
        "ACEMUSIC_AUDIO_VRAM_GIB": "3.5",
    }
    assert plan.torch_spec == "torch==2.14.1" and "cu126" in plan.torch_index


def test_a_turing_card_turns_compile_off_and_the_half_decoder_off_and_keeps_the_default_torch():
    plan = plan_for_gpu(8.0, 7.5, 32.0)

    assert plan.env["ACEMUSIC_COMPILE"] == "0" and plan.env["ACEMUSIC_DECODER_HALF"] == "0"
    assert plan.torch_spec is None


def test_a_staged_nvidia_take_needs_12_gib_of_host_memory_so_a_12_gib_pod_passes():
    # Measured peaks: 11.6 GiB RSS on a GTX 1070 for a full song; 8 GiB was killed.
    for cc in (6.1, 7.5, 8.6):
        assert plan_for_gpu(8.0, cc, 8.0) is None
        assert plan_for_gpu(8.0, cc, 11.9) is None
        assert plan_for_gpu(8.0, cc, 12.0) is not None
        assert plan_for_gpu(8.0, cc, 15.0) is not None


def test_a_12_gib_cgroup_limit_reads_as_12_gib_and_is_accepted(tmp_path, monkeypatch):
    limit = tmp_path / "memory.max"
    limit.write_text(str(12 * 2**30) + "\n")
    real_path = plan_module.Path
    monkeypatch.setattr(
        plan_module,
        "Path",
        lambda p: limit if p == "/sys/fs/cgroup/memory.max" else real_path(p),
    )

    assert plan_module.host_ram_gib() == 12.0
    assert plan_for_gpu(8.0, 6.1, plan_module.host_ram_gib()) is not None


def test_an_8_gb_turing_card_loads_int4_with_every_low_memory_switch():
    plan = plan_for_gpu(8.0, 7.5, 32.0)

    assert plan.language_model_folder == "lm-int4"
    assert plan.env["ACEMUSIC_LOW_VRAM"] == "1" and plan.env["ACEMUSIC_SPLIT_VOCAB"] == "1"
    assert plan.env["ACEMUSIC_AUDIO_VRAM_GIB"] == "3.5"


def test_an_ampere_card_keeps_flashs_defaults():
    plan = plan_for_gpu(24.0, 8.6, 64.0)

    assert plan.env == {} and plan.torch_spec is None and plan.language_model_folder == "lm"


@pytest.mark.parametrize(
    ("gib", "folder"), [(4.0, "lm-int4"), (6.0, "lm-int4"), (8.0, "lm-int4"), (12.0, "lm")]
)
def test_a_small_card_loads_the_int4_folder_through_target(gib, folder):
    assert plan_for_gpu(gib, 8.6, 32.0).language_model_folder == folder


def test_a_card_below_the_smallest_row_flash_tried_has_no_plan():
    assert plan_for_gpu(3.0, 8.6, 32.0) is None


@pytest.mark.parametrize(
    ("chip", "staged"),
    [
        ("Apple M5 Max", False),
        ("Apple M3 Ultra", False),
        ("Apple M2", True),
        ("Apple M4 Pro", True),
    ],
)
def test_apple_streams_on_max_and_ultra_and_stages_elsewhere(chip, staged):
    plan = plan_for_apple(chip)

    assert plan.staged is staged and plan.bits == 4 and plan.language_model_folder == "lm-mlx-4bit"


def test_a_16_gb_mac_runs_flash_staged_and_an_8_gb_mac_does_not():
    plan = flash_plan(HostMemory(unified_gib=16.0, chip="Apple M2"))

    assert plan is not None and plan.staged
    assert not flash_fits(HostMemory(unified_gib=8.0, chip="Apple M2"))
    assert not flash_fits(HostMemory())


def test_a_max_mac_falls_from_streamed_to_staged_and_a_small_mac_has_one_rung():
    big = flash_rungs(HostMemory(unified_gib=128.0, chip="Apple M5 Max"))
    small = flash_rungs(HostMemory(unified_gib=16.0, chip="Apple M2"))

    assert [r.name for r in big] == ["streamed", "staged"]
    assert [r.name for r in small] == ["staged"]


def test_an_nvidia_card_falls_to_the_int4_model_with_every_low_memory_switch():
    first, light = flash_rungs(HostMemory(gpu_gib=24.0, compute_cap=8.6, host_ram_gib=64.0))

    assert first.language_model_folder == "lm" and light.language_model_folder == "lm-int4"
    assert light.env["ACEMUSIC_LOW_VRAM"] == "1" and light.env["ACEMUSIC_DECODER_HALF"] == "0"


def test_a_plan_already_that_light_has_nothing_behind_it():
    plan = plan_for_gpu(4.0, 7.5, 32.0)

    assert rungs(plan) == (plan,)


def test_the_script_prints_the_plan_as_shell_assignments(monkeypatch, capsys):
    monkeypatch.setattr(plan_module, "nvidia_card", lambda: (12.0, 6.1))
    monkeypatch.setattr(plan_module, "host_ram_gib", lambda: 16.0)

    assert plan_module.main(["shell"]) == 0
    out = capsys.readouterr().out
    assert "FLASH_LM_FOLDER='lm'" in out and "FLASH_TORCH_SPEC='torch==2.14.1'" in out


def test_the_script_says_so_on_a_host_without_a_card(monkeypatch, capsys):
    monkeypatch.setattr(plan_module, "nvidia_card", lambda: None)

    assert plan_module.main(["shell"]) == 1
    assert "cannot run" in capsys.readouterr().err


def test_the_weights_fetch_holds_only_the_language_model_folder_the_plan_picked():
    spec = importlib.util.spec_from_file_location(
        "fetch_flash_weights", Path(__file__).parent.parent / "scripts" / "fetch_flash_weights.py"
    )
    fetch = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fetch)

    patterns = fetch.patterns_for("lm-int4")

    assert "lm-int4/*" in patterns and "lm/*" not in patterns
