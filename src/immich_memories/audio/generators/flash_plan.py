"""How Flash runs on this host: runtime, precision, staged or streamed, and the switches.

Standard library only, so `scripts/install_flash.sh` can run this file by itself on a bare
machine before anything of the app is installed (`python3 flash_plan.py shell`).

Apple silicon follows Flash's own launch table (`src/crates/acemusic/src/plan.rs`, v0.3.2, unchanged since v0.3.1, the
code behind `acemusic hardware`, which no Python function exposes): a Max or Ultra streams, every
other chip stages, both on MLX with the 4-bit language model.

NVIDIA does not follow that table. Its rows assume vLLM, and vLLM needs a compute capability of
7.0 or more and a large install. The app installs the `pytorch` extra only, and without vLLM
Flash's own default (`language_model_default`) is the captured-graph runtime `nanovllm`, which
loads the `lm/` folder (BF16) or a pack-quantized one given as `--target`; `--bits` does not
pick `lm-int4` there. What is encoded below was run on two cluster cards, each with
Flash v0.3.1 and the `pytorch` extra, a 30 s take through `scripts/flash_probe.py`:

* GTX 1070 (Pascal, 6.1, 8 GB): worked staged with the BF16 language model, `ACEMUSIC_LOW_VRAM=1`
  and `ACEMUSIC_SPLIT_VOCAB=1`. 350 s wall, peak 7,473 MiB of VRAM, 11,074 MiB of host memory,
  75 bpm. The default torch (2.16, CUDA 13.2) has no Pascal kernels ("no kernel image"); torch
  2.14.1 from the cu126 index does.
* T1000 (Turing, 7.5, 8 GB): the same plus `ACEMUSIC_COMPILE=0`, `ACEMUSIC_DECODER_HALF=0` and
  `ACEMUSIC_AUDIO_VRAM_GIB=3.5`. With the BF16 model: 313 s cold, peak 7,320 MiB of VRAM,
  12,686 MiB of host memory. With `lm-int4` (the plan for 8 GB): 298 s cold (language model about
  148 s, DiT and decoder about 146 s), 192 s warm (63 s and 125 s), peak 3,694 MiB of VRAM,
  10.5 to 11.7 GB of host memory, audio fine. INT4 without LOW_VRAM and SPLIT_VOCAB ran out of
  CUDA memory in the DiT (7.58 GB peak). Before that: with TorchInductor on, the worker went past
  8 GiB of host memory and thrashed; with compile off and the float16 decoder it rendered and then
  failed with `non-finite latent or PCM` (Turing has no BF16); with the float32 decoder at 8 GiB
  of host memory it was OOM-killed.

The worst measured peak of host memory is 11.6 GiB RSS (a full song on a GTX 1070), so
`MIN_NVIDIA_HOST_RAM_GIB` is 12 GiB: a pod with a 12 GiB limit and a 16 GB machine must pass. Cards of 8.5 GiB and below load `lm-int4`. These cards take 3 to 6
minutes for 30 s of music; they are a way to make music on a machine that has one, and a cluster
should use the Mac instead.

Not run: Ampere and newer, cards of 6 GB or less, and cards of 10 GB or more. They get the same runtime and Flash's own memory switches for their size.
Triton compiles a small launcher at run time and needs a C compiler; `install_flash.sh` adds one
(the `ziglang` package behind a `cc` wrapper) where the host has none.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from dataclasses import dataclass, field, replace
from pathlib import Path

# Below this no row has been tried, not even by emulation (Flash's SMALLEST_GIB).
SMALLEST_GPU_GIB = 3.5
# Apple silicon: a staged 60 s take measured about 7 GB of system memory; see the docs.
APPLE_FLOOR_GIB = 16.0
# Host memory a staged NVIDIA take needs: the worst measured peak is 12.7 GB resident (Turing,
# BF16), 11.6 GiB RSS for a full song on a GTX 1070, and 8 GiB was OOM-killed. The floor is
# 12 GiB, so a pod with a 12 GiB limit (the cgroup limit reads as exactly 12.0) and a 16 GB
# machine (about 15 GiB) both pass.
MIN_NVIDIA_HOST_RAM_GIB = 12.0
# torch builds with kernels for Pascal and Volta; the default wheel has none.
OLD_GPU_TORCH = "torch==2.14.1"
OLD_GPU_TORCH_INDEX = "https://download.pytorch.org/whl/cu126"


@dataclass(frozen=True)
class FlashPlan:
    """The launch choices for one host."""

    staged: bool
    # "mlx" on Apple silicon, "nanovllm" on NVIDIA.
    runtime: str = "mlx"
    # The language model width for `--bits`: 4 on MLX, None where the folder fixes it.
    bits: int | None = 4
    # Environment variables the model workers read.
    env: dict[str, str] = field(default_factory=dict)
    # The language model folder the weights fetch must have installed.
    language_model_folder: str = "lm-mlx-4bit"
    # A torch build that replaces the default wheel (old cards), and the index it comes from.
    torch_spec: str | None = None
    torch_index: str | None = None
    # How this rung runs, for a log line: "streamed", "staged" or "staged, low memory".
    name: str = "staged"


def is_large_chip(chip: str) -> bool:
    """Whether an Apple chip name ("Apple M5 Max") is a Max or an Ultra."""
    return any(word in ("Max", "Ultra") for word in chip.split())


def plan_for_apple(chip: str) -> FlashPlan:
    """Flash on Apple silicon: streamed on a Max or Ultra, staged on every other chip."""
    large = is_large_chip(chip)
    return FlashPlan(staged=not large, name="staged" if not large else "streamed")


# (up to GiB, ACEMUSIC_AUDIO_VRAM_GIB) from Flash's rows; ACEMUSIC_LOW_VRAM runs up to 12.5 GiB
# and ACEMUSIC_SPLIT_VOCAB up to 10.5. A card sold as 8 GB reports a little less or more.
_AUDIO_VRAM = ((5.5, 3.0), (6.5, 4.0), (8.5, 3.5), (12.5, 4.0))
_LOW_VRAM_UP_TO = 12.5
_SPLIT_VOCAB_UP_TO = 10.5
# Up to here the language model is Flash's INT4 folder, which loads through --target. It is 8.5
# because a T1000 (8 GB) measured BF16 at 7,320 MiB of VRAM, with no room left for the DiT, and
# INT4 at 3,694 MiB; a card sold as 8 GB reports up to 8.5 GiB. Bigger cards keep BF16.
_INT4_UP_TO = 8.5


def plan_for_gpu(
    gib: float, compute_cap: float | None = None, host_ram_gib: float | None = None
) -> FlashPlan | None:
    """The plan for an NVIDIA card, or None when it or its host is too small."""
    if gib < SMALLEST_GPU_GIB:
        return None
    env: dict[str, str] = {}
    if gib <= _LOW_VRAM_UP_TO:
        env["ACEMUSIC_LOW_VRAM"] = "1"
    if gib <= _SPLIT_VOCAB_UP_TO:
        env["ACEMUSIC_SPLIT_VOCAB"] = "1"
    for up_to, audio_gib in _AUDIO_VRAM:
        if gib <= up_to:
            env["ACEMUSIC_AUDIO_VRAM_GIB"] = str(audio_gib)
            break
    if host_ram_gib is not None and host_ram_gib < MIN_NVIDIA_HOST_RAM_GIB:
        return None
    torch_spec = torch_index = None
    if compute_cap is not None:
        if 7.0 <= compute_cap < 8.0:
            # Turing: no BF16, so the decoder runs in float32, and TorchInductor is left off.
            env |= {"ACEMUSIC_COMPILE": "0", "ACEMUSIC_DECODER_HALF": "0"}
        if compute_cap < 7.5:
            torch_spec, torch_index = OLD_GPU_TORCH, OLD_GPU_TORCH_INDEX
    return FlashPlan(
        staged=True,
        runtime="nanovllm",
        bits=None,
        env=env,
        language_model_folder="lm-int4" if gib <= _INT4_UP_TO else "lm",
        torch_spec=torch_spec,
        torch_index=torch_index,
    )


# What the lightest NVIDIA rung adds: every switch Flash has for a small card, the float32
# decoder and no TorchInductor (the compiled graphs are what pushed a T1000 past 8 GiB).
_LIGHT_SWITCHES = {
    "ACEMUSIC_LOW_VRAM": "1",
    "ACEMUSIC_SPLIT_VOCAB": "1",
    "ACEMUSIC_AUDIO_VRAM_GIB": "3.0",
    "ACEMUSIC_COMPILE": "0",
    "ACEMUSIC_DECODER_HALF": "0",
}


def rungs(plan: FlashPlan) -> tuple[FlashPlan, ...]:
    """The plan and, behind it, the lighter one a failed take falls to; best first.

    A Max or Ultra Mac streams, then stages. An NVIDIA card runs its plan, then the same
    runtime with the INT4 language model and every low-memory switch; a plan that is already
    that light has nothing behind it. Where `lm-int4` is not installed that rung is skipped.
    """
    if plan.runtime == "mlx":
        return (plan, replace(plan, staged=True, name="staged")) if not plan.staged else (plan,)
    light = replace(
        plan,
        env=plan.env | _LIGHT_SWITCHES,
        language_model_folder="lm-int4",
        name="staged, low memory",
    )
    same = light.env == plan.env and light.language_model_folder == plan.language_model_folder
    return (plan,) if same else (plan, light)


def nvidia_card() -> tuple[float, float | None] | None:
    """(memory in GiB, compute capability) of the first NVIDIA card, from `nvidia-smi`."""
    if not shutil.which("nvidia-smi"):
        return None
    try:
        out = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=memory.total,compute_cap",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=15,
        ).stdout
        memory, _, capability = out.splitlines()[0].partition(",")
        cap = capability.strip()
        return float(memory) / 1024, float(cap) if cap.replace(".", "", 1).isdigit() else None
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None


def host_ram_gib() -> float | None:
    """Memory this process may use: the container's limit when it has one, else the machine's."""
    for path in ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes"):
        try:
            value = Path(path).read_text().strip()
        except OSError:
            continue
        if value.isdigit() and int(value) < 1 << 50:
            return int(value) / 2**30
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal:"):
                return int(line.split()[1]) / 2**20
    except (OSError, ValueError, IndexError):
        return None
    return None


def plan_for_this_host() -> FlashPlan | None:
    """The plan for the machine this runs on (Linux with NVIDIA; the app reads its own host)."""
    card = nvidia_card()
    if card is None:
        return None
    return plan_for_gpu(card[0], card[1], host_ram_gib())


def main(argv: list[str]) -> int:
    """`shell` prints the plan as shell assignments, `json` as JSON; `install_flash.sh` evals it."""
    plan = plan_for_this_host()
    if plan is None:
        print(
            "This host cannot run ACE Music V1 Flash (no NVIDIA card or too little memory)",
            file=sys.stderr,
        )
        return 1
    fields = {
        "FLASH_LM_FOLDER": plan.language_model_folder,
        "FLASH_TORCH_SPEC": plan.torch_spec or "",
        "FLASH_TORCH_INDEX": plan.torch_index or "",
    }
    if argv[:1] == ["json"]:
        print(json.dumps(fields | {"env": plan.env, "staged": plan.staged}))
    else:
        print("\n".join(f"{name}='{value}'" for name, value in fields.items()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
