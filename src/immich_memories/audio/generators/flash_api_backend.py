"""ACE Music V1 Flash made by a Flash service on another host (`flash_service`).

The cluster cannot run Flash, so `advanced.ace_step.flash_api_url` points at a Mac that does.
This backend sends the film's take (caption, key, meter, seed and the mood's tempo band, the
fields a local take gives its worker), waits for the job, and downloads the WAV. The server makes
one take at a time: a busy answer is waited out, up to the configured timeout. A server that
does not answer, or a take that fails, raises, and the music ladder falls to the next rung and
finally to the bundled library, as it does for ACE-Step's API mode.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Any

import httpx

from immich_memories.audio.generators.ace_step_api_retry import send_with_retry
from immich_memories.audio.generators.base import (
    GenerationFailure,
    GenerationRequest,
    GenerationResult,
    MusicGenerator,
)
from immich_memories.audio.generators.flash_backend import FLASH_NAME, keep_score, take_fields
from immich_memories.audio.generators.music_take import take_timeout

logger = logging.getLogger(__name__)

POLL_SECONDS = 3.0
# The longest a busy server is waited on between two asks, whatever it says.
_MAX_BUSY_WAIT_SECONDS = 30.0
_HEALTH_WINDOW_SECONDS = 6.0
# A host that is down at submit is not waited for: the film moves on to its next rung.
_SUBMIT_WINDOW_SECONDS = 15.0
# What a service from before 1.2 refuses to go past.
_OLD_SERVICE_TAKE_SECONDS = 300


@dataclass
class FlashApiConfig:
    """Where the Flash service is, and how long to wait for it (`music_take.take_timeout`)."""

    api_url: str
    api_key: str = ""
    timeout_seconds: int = 3600


def _busy_wait(response: httpx.Response) -> float:
    """How long a busy answer asks to wait: its Retry-After, kept within bounds."""
    try:
        asked = float(response.headers.get("Retry-After", POLL_SECONDS))
    except ValueError:
        asked = POLL_SECONDS
    return min(max(asked, 0.0), _MAX_BUSY_WAIT_SECONDS)


class FlashApiBackend(MusicGenerator):
    """ACE Music V1 Flash, made by a Flash service."""

    def __init__(self, config: FlashApiConfig):
        self.config = config
        self._longest_take: int | None = None

    @property
    def name(self) -> str:
        return f"{FLASH_NAME} (server)"

    @property
    def max_take_seconds(self) -> int | None:
        """No limit, unless the service that answered is an older one that has its own."""
        return self._longest_take

    def _client(self) -> httpx.AsyncClient:
        headers = {"Authorization": f"Bearer {self.config.api_key}"} if self.config.api_key else {}
        return httpx.AsyncClient(
            base_url=self.config.api_url.rstrip("/"),
            headers=headers,
            timeout=httpx.Timeout(connect=10.0, read=60.0, write=30.0, pool=None),
        )

    async def is_available(self) -> bool:
        """Whether the server answers and has Flash ready; an asleep host is simply not."""
        try:
            async with self._client() as client:
                response = await send_with_retry(
                    lambda: client.get("/health"),
                    "health",
                    window=_HEALTH_WINDOW_SECONDS,
                    service="Flash server",
                )
            health = response.json()
            self._longest_take = None if health.get("any_length") else _OLD_SERVICE_TAKE_SECONDS
            if self._longest_take:
                logger.warning(
                    "The Flash server runs an older version that makes at most %d s of music; a "
                    "longer film loops its song. Update Immich Memories on that server",
                    self._longest_take,
                )
            return health.get("status") == "ok"
        except (httpx.HTTPError, ValueError, AttributeError):
            logger.info("The Flash server does not answer; trying next...")
            return False

    async def generate(
        self, request: GenerationRequest, progress_callback: Any | None = None
    ) -> GenerationResult:
        """Make one take on the server and download it."""
        request.output_dir.mkdir(parents=True, exist_ok=True)
        output = request.output_dir / f"flash_v{request.variation_index}.wav"
        fields, caption = take_fields(request)
        allowed = take_timeout(self.config.timeout_seconds, fields["duration"])
        if progress_callback:
            progress_callback("generating", 0, {"caption": caption.caption})
        async with self._client() as client:
            job_id = await self._submit(client, fields, time.monotonic() + allowed)
            started = time.monotonic()
            # Time spent queueing behind another film is not taken from this song.
            done = await self._wait(client, job_id, started + allowed, progress_callback)
            audio = await send_with_retry(
                lambda: client.get(f"/v1/takes/{job_id}/audio"),
                "download",
                service="Flash server",
            )
            output.write_bytes(audio.content)
            await self._forget(client, job_id)
        if progress_callback:
            progress_callback("completed", 100, {})
        data = done["result"]
        logger.info(
            "%s generated %s (%.0f s in %.0f s): planned %.0f bpm, kept %d bpm",
            self.name,
            output.name,
            data["seconds"],
            time.monotonic() - started,
            data["planned_bpm"],
            data["bpm"],
        )
        return GenerationResult(
            audio_path=output,
            duration_seconds=data["seconds"],
            prompt=caption.caption,
            backend_name=self.name,
            metadata={
                "caption": caption.caption,
                "planned_caption": data.get("planned_caption", ""),
                "bpm": data["bpm"],
                "planned_bpm": data["planned_bpm"],
                "bpm_band": fields["bpm_band"],
                "key_scale": fields["keyscale"],
                "time_signature": fields["timesignature"],
                "model_variant": FLASH_NAME,
                "music_brief": request.brief is not None,
                "mode": "api",
                "task_id": job_id,
                "score_path": keep_score(data, output),
            },
        )

    async def _submit(
        self, client: httpx.AsyncClient, fields: dict[str, Any], deadline: float
    ) -> str:
        """Post the take; while the server says it is busy, wait as long as it asks and retry."""
        while True:
            try:
                response = await send_with_retry(
                    lambda: client.post("/v1/takes", json=fields),
                    "submit",
                    window=_SUBMIT_WINDOW_SECONDS,
                    service="Flash server",
                )
                return response.json()["id"]
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code != httpx.codes.CONFLICT:
                    raise
                wait = _busy_wait(exc.response)
            if time.monotonic() + wait > deadline:
                raise TimeoutError("the Flash server stayed busy until the timeout") from None
            logger.info("The Flash server is busy; asking again in %.0f s", wait)
            await asyncio.sleep(wait)

    async def _wait(
        self,
        client: httpx.AsyncClient,
        job_id: str,
        deadline: float,
        progress_callback: Any | None,
    ) -> dict[str, Any]:
        """Poll until the take is done; raises when it failed, was lost or ran out of time."""
        while True:
            if time.monotonic() > deadline:
                raise TimeoutError("the Flash take timed out")
            try:
                response = await send_with_retry(
                    lambda: client.get(f"/v1/takes/{job_id}"), "poll", service="Flash server"
                )
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code == httpx.codes.NOT_FOUND:
                    raise GenerationFailure(
                        "the Flash server lost the take",
                        reason="the Flash server lost the take, it probably restarted",
                    ) from None
                raise
            body = response.json()
            if body["state"] == "done":
                return body
            if body["state"] == "failed":
                raise GenerationFailure(
                    "the Flash server could not make the take",
                    reason=f"the Flash server failed the take: {body.get('error', 'unknown')}",
                )
            if progress_callback:
                progress_callback("generating", 50, {"elapsed": body.get("elapsed_seconds")})
            await asyncio.sleep(POLL_SECONDS)

    @staticmethod
    async def _forget(client: httpx.AsyncClient, job_id: str) -> None:
        """Free the server's copy; a failure leaves it to expire, and the film has its audio."""
        try:
            await client.delete(f"/v1/takes/{job_id}")
        except httpx.HTTPError:
            logger.debug("The Flash server kept its copy of the take; it expires there")

    async def health_check(self) -> dict[str, Any]:
        return {"backend": self.name, "available": await self.is_available()}
