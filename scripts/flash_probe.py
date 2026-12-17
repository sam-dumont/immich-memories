#!/usr/bin/env python3
"""Make one short Flash take on this host and report what it cost. Runs in `.venv-flash`.

    .venv-flash/bin/python .venv-flash/flash/flash_probe.py 30

It builds the request the app sends (`flash_backend.worker_request`) from this host's plan
(`flash_plan.py`, the file beside it), runs `flash_worker.py` as the app does, and samples the
card's memory and the worker tree's resident memory while it runs. Nothing is uploaded and
nothing of the app is needed.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import wave
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import flash_plan  # noqa: E402


def _descendants(root: int) -> list[int]:
    children: dict[int, list[int]] = {}
    for entry in Path("/proc").iterdir():
        if entry.name.isdigit():
            try:
                parent = int((entry / "stat").read_text().rsplit(")", 1)[1].split()[1])
            except (OSError, ValueError, IndexError):
                continue
            children.setdefault(parent, []).append(int(entry.name))
    found, stack = [root], [root]
    while stack:
        for child in children.get(stack.pop(), []):
            found.append(child)
            stack.append(child)
    return found


def _rss_mib(pids: list[int]) -> float:
    total = 0
    for pid in pids:
        try:
            for line in Path(f"/proc/{pid}/status").read_text().splitlines():
                if line.startswith("VmRSS:"):
                    total += int(line.split()[1])
        except OSError:
            continue
    return total / 1024


def _vram_mib() -> float:
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=10,
        ).stdout
        return float(out.splitlines()[0])
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return 0.0


def _installed_torch() -> str:
    try:
        import torch

        return f"torch {torch.__version__} (CUDA {torch.version.cuda})"
    except ImportError:
        return "no torch"


def main() -> int:
    seconds = float(sys.argv[1]) if len(sys.argv) > 1 else 30.0
    plan = flash_plan.plan_for_this_host()
    if plan is None:
        print("PROBE FAIL: this host has no Flash plan (see flash_plan.py)")
        return 2
    default = "~/.local/share/acemusic/models"
    models = Path(os.environ.get("ACEMUSIC_MODELS_DIR", default)).expanduser()
    out = Path(tempfile.mkdtemp(prefix="flash-probe-"))
    request = {
        "models": str(models),
        "staged": plan.staged,
        "bits": plan.bits,
        "runtime": plan.runtime,
        "language_model": plan.language_model_folder,
        "env": plan.env,
        "caption": "warm acoustic piano and soft strings, gentle, nostalgic",
        "keyscale": "C major",
        "timesignature": "4",
        "duration": seconds,
        "seed": 7,
        "bpm_band": [60, 110],
        "output": str(out / "take.wav"),
    }
    print("PROBE plan:", json.dumps({k: v for k, v in request.items() if k != "caption"}))
    print(
        f"PROBE torch: wanted {plan.torch_spec or 'the default wheel'}"
        f" from {plan.torch_index or 'PyPI'}; installed {_installed_torch()}"
    )
    peak = {"vram": 0.0, "rss": 0.0}
    done = threading.Event()
    started = time.monotonic()
    proc = subprocess.Popen(
        [sys.executable, "-I", str(HERE / "flash_worker.py"), str(out / "result.json")],
        stdin=subprocess.PIPE,
        text=True,
    )

    def sample() -> None:
        while not done.is_set():
            peak["vram"] = max(peak["vram"], _vram_mib())
            peak["rss"] = max(peak["rss"], _rss_mib(_descendants(proc.pid)))
            time.sleep(1)

    thread = threading.Thread(target=sample, daemon=True)
    thread.start()
    proc.communicate(json.dumps(request))
    done.set()
    thread.join()
    wall = time.monotonic() - started
    print(
        f"PROBE exit={proc.returncode} wall={wall:.0f}s peak_vram={peak['vram']:.0f}MiB "
        f"peak_host_rss={peak['rss']:.0f}MiB"
    )
    result = out / "result.json"
    if proc.returncode != 0 or not result.is_file():
        print("PROBE FAIL: the worker did not finish; its output is above")
        return 1
    print("PROBE result:", result.read_text()[:300])
    with wave.open(str(out / "take.wav")) as audio:
        length = audio.getnframes() / audio.getframerate()
        print(f"PROBE audio: {length:.1f}s at {audio.getframerate()} Hz")
    print("PROBE OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
