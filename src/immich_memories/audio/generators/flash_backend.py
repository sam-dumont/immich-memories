"""ACE Music V1 Flash music generation backend.

Flash runs in its own Python environment (`flash_environment.flash_python`), one worker process
per take (`flash_worker`). The worker drives Flash's Python pipeline directly. Flash also ships a
local HTTP service, but that is a Rust program with no prebuilt release for the machines this app
runs on, so a worker is the one route that needs nothing built beyond `make install-flash`.

This module turns a GenerationRequest into a caption, a key and a tempo band, and the worker's
answer into a GenerationResult. The caption, key and meter come from the film as for ACE-Step;
Flash plans the tempo and the worker keeps it inside the mood's band (`flash_tempo`).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from immich_memories.audio.generators import flash_environment
from immich_memories.audio.generators.ace_step_model_choice import flash_plan, measure_host
from immich_memories.audio.generators.base import (
    GenerationFailure,
    GenerationRequest,
    GenerationResult,
    GenerationTimeout,
    MusicGenerator,
)
from immich_memories.audio.generators.flash_brief import brief_caption
from immich_memories.audio.generators.flash_plan import FlashPlan
from immich_memories.audio.generators.flash_shape import make_take
from immich_memories.audio.generators.flash_tempo import tempo_band
from immich_memories.audio.generators.music_take import (
    caption_for,
    pinned_key_and_meter,
    take_duration,
    take_seed,
    take_timeout,
)
from immich_memories.audio.score_shape import FilmShape

logger = logging.getLogger(__name__)

FLASH_NAME = "ACE Music V1 Flash"
_WORKER = Path(__file__).with_name("flash_worker.py")


@dataclass
class FlashConfig:
    """Configuration for the Flash backend."""

    timeout_seconds: int = 3600


def worker_failure(returncode: int, stderr: str) -> str:
    """Why a worker died, in words safe for a log (never its raw output)."""
    text = stderr.lower()
    if "out of memory" in text or "outofmemory" in text:
        return "out of memory"
    if "non-finite" in text:
        return "non-finite audio"
    if "cuda error" in text or "no kernel image" in text:
        return "CUDA error"
    if returncode in (-9, 137):
        return "worker killed (out of host memory?)"
    return f"worker exited with status {returncode}"


def run_worker(python: Path, payload: dict[str, Any], timeout_seconds: float) -> dict[str, Any]:
    """Run the worker for one take and return its result; the model is gone when it returns."""
    # Weights come from `make install-flash`; a render never downloads, and the library
    # installs the Hugging Face hub, which would otherwise look for updates.
    env = os.environ | {"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"}
    with tempfile.TemporaryDirectory(prefix="flash-result-") as directory:
        result_path = Path(directory) / "result.json"
        try:
            done = subprocess.run(
                [str(python), "-I", str(_WORKER), str(result_path)],
                input=json.dumps(payload),
                text=True,
                stderr=subprocess.PIPE,
                timeout=timeout_seconds,
                env=env,
            )
        except subprocess.TimeoutExpired as exc:
            raise GenerationTimeout("Flash worker timed out", reason="timed out") from exc
        if done.returncode != 0:
            reason = worker_failure(done.returncode, done.stderr or "")
            raise GenerationFailure(f"Flash worker failed: {reason}", reason=reason)
        return json.loads(result_path.read_text())


def keep_score(data: dict[str, Any], audio_path: Path) -> Path | None:
    """Keep the take's score beside its audio; None when Flash sent none or it can't be written.

    A take shaped to its film keeps Flash's own score and the plan beside it.
    """
    _keep_shape(data, audio_path)
    if not (text := data.get("abc")):
        return None
    path = audio_path.with_suffix(".abc")
    try:
        path.write_text(str(text), encoding="utf-8")
    except (OSError, UnicodeError):
        logger.warning("The take's score could not be kept")
        return None
    return path


def _keep_shape(data: dict[str, Any], audio_path: Path) -> None:
    try:
        if own := data.get("own_abc"):
            audio_path.with_suffix(".own.abc").write_text(str(own), encoding="utf-8")
        if shape := data.get("shape"):
            audio_path.with_suffix(".shape.json").write_text(json.dumps(shape, indent=2))
    except (OSError, UnicodeError, TypeError):
        logger.warning("The take's song plan could not be kept")


def take_fields(request: GenerationRequest) -> tuple[dict[str, Any], Any]:
    """What a take is asked of Flash, as a host that runs Flash reads it, and its caption.

    The same fields go to the worker here and over the wire to a Flash service
    (`flash_api_backend`, `flash_service`): the film's caption, key, meter and seed, and the
    tempo band of its mood and style. The key is spelled as the app writes it.
    """
    brief = request.brief
    caption = brief_caption(brief) if brief else caption_for(request)
    key_scale, time_signature = pinned_key_and_meter(request, caption)
    fields = {
        "caption": caption.caption,
        "keyscale": key_scale,
        "timesignature": time_signature,
        "duration": take_duration(request),
        # Flash draws a seed itself when it gets none; a film's takes need theirs to stay related.
        "seed": take_seed(request),
        "bpm_band": list(
            brief.tempo_range if brief else tempo_band(caption.mood_key, caption.style_key)
        ),
        "mood": caption.mood_key,
        "style": caption.style_key,
    }
    return fields, caption


def worker_payload(
    fields: dict[str, Any], models: Path, plan: FlashPlan, output: Path
) -> dict[str, Any]:
    """The JSON the worker reads on stdin for one take of `take_fields` on one rung."""
    return {
        "models": str(models),
        "staged": plan.staged,
        "bits": plan.bits,
        "runtime": plan.runtime,
        "language_model": plan.language_model_folder,
        "env": plan.env,
        "caption": fields["caption"],
        "keyscale": _flash_key(fields["keyscale"]),
        "timesignature": fields["timesignature"],
        "duration": fields["duration"],
        "seed": fields["seed"],
        "bpm_band": list(fields["bpm_band"]),
        # A run that stops at the score, or plays a given one; `make_take` asks for these.
        **{name: fields[name] for name in ("score_only", "score", "bpm") if name in fields},
        "output": str(output),
    }


def worker_request(
    request: GenerationRequest, models: Path, plan: FlashPlan, output: Path
) -> tuple[dict[str, Any], Any]:
    """What the worker is told for one take, and the caption it was built from."""
    fields, caption = take_fields(request)
    return worker_payload(fields, models, plan, output), caption


def _flash_key(key_scale: str) -> str:
    """Flash spells flats with the flat sign: "Bb major" is "B♭ major" to it."""
    root, _, mode = key_scale.partition(" ")
    return f"{root[0]}{'♭' if root[1:] == 'b' else root[1:]} {mode}".strip()


class FlashBackend(MusicGenerator):
    """ACE Music V1 Flash, run in its own environment."""

    def __init__(self, config: FlashConfig | None = None, plan: FlashPlan | None = None):
        self.config = config or FlashConfig()
        # One rung of the ladder (`flash_plan.rungs`); None reads this host's best.
        self._plan = plan

    @property
    def plan(self) -> FlashPlan:
        if self._plan is None:
            self._plan = flash_plan(measure_host())
        if self._plan is None:
            raise RuntimeError("This host has too little memory for ACE Music V1 Flash")
        return self._plan

    @property
    def name(self) -> str:
        return f"{FLASH_NAME} ({self._plan.name})" if self._plan else FLASH_NAME

    async def is_available(self) -> bool:
        """Whether Flash's environment and weights are installed."""
        if flash_environment.flash_python() is None:
            logger.warning("%s", flash_environment.install_hint())
            return False
        folder = flash_environment.models_dir() / self.plan.language_model_folder
        if self._plan and not (folder / "config.json").is_file():
            logger.info("%s needs %s, which is not installed", self.name, folder.name)
            return False
        if missing := flash_environment.missing_weights(flash_environment.models_dir()):
            logger.warning(
                "Flash weights are missing (%s); %s",
                ", ".join(missing),
                flash_environment.install_hint(),
            )
            return False
        return True

    async def generate(
        self, request: GenerationRequest, progress_callback: Any | None = None
    ) -> GenerationResult:
        """Generate one take with Flash, in the Flash environment."""
        from immich_memories.local_inference import finish_model_work, local_models

        python = flash_environment.flash_python()
        if python is None:
            raise RuntimeError(flash_environment.install_hint())
        request.output_dir.mkdir(parents=True, exist_ok=True)
        output = request.output_dir / f"flash_v{request.variation_index}.wav"
        payload, caption = worker_request(
            request, flash_environment.models_dir(), self.plan, output
        )
        if progress_callback:
            progress_callback("generating", 0, {"caption": caption.caption})
        async with local_models.exclusive():
            local_models.prepare_audio()
            data = await finish_model_work(self._run_worker(python, payload, request.film_shape))
        if progress_callback:
            progress_callback("completed", 100, {})
        logger.info(
            "%s generated %s (%.0f s): planned %.0f bpm, kept %d bpm (%s band %d-%d)",
            self.name,
            output.name,
            data["seconds"],
            data["planned_bpm"],
            data["bpm"],
            caption.mood_key or "default",
            *payload["bpm_band"],
        )
        return GenerationResult(
            audio_path=Path(data["audio_path"]),
            duration_seconds=data["seconds"],
            prompt=caption.caption,
            backend_name=self.name,
            metadata={
                "caption": caption.caption,
                "planned_caption": data["planned_caption"],
                "bpm": data["bpm"],
                "planned_bpm": data["planned_bpm"],
                "bpm_band": payload["bpm_band"],
                "key_scale": payload["keyscale"],
                "time_signature": payload["timesignature"],
                "model_variant": FLASH_NAME,
                "music_brief": request.brief is not None,
                "staged": payload["staged"],
                "mode": "lib",
                "score_path": keep_score(data, Path(data["audio_path"])),
                "ending_from": (data.get("shape") or {}).get("ending_from"),
            },
        )

    async def _run_worker(
        self, python: Path, payload: dict[str, Any], shape: FilmShape | None
    ) -> dict[str, Any]:
        allowed = take_timeout(self.config.timeout_seconds, payload["duration"])

        async def run(asked: dict[str, Any]) -> dict[str, Any]:
            return await asyncio.to_thread(run_worker, python, asked, allowed)

        return await make_take(run, payload, shape)

    async def health_check(self) -> dict[str, Any]:
        return {"backend": self.name, "available": await self.is_available()}
