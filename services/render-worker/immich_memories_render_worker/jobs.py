"""One GPU lane, bounded admission and validated, single-use artifacts."""

import ctypes
import hashlib
import json
import os
import shutil
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID, uuid4

from immich_memories.processing.output_contract import validate_output
from immich_memories.processing.render_control import RenderControl, RenderStopped
from immich_memories.security import credential_fingerprint, sanitize_error_message
from immich_memories_render_worker.access import request_secrets
from immich_memories_render_worker.admission import job_identity
from immich_memories_render_worker.models import JobStatus, RenderRequest
from immich_memories_render_worker.renderer import RenderArtifact, Renderer
from immich_memories_render_worker.settings import WorkerSettings
from immich_memories_render_worker.store import (
    JobConflict,
    JobJournal,
    JobRepository,
    MemoryJobRepository,
)


def _now() -> datetime:
    return datetime.now(UTC)


def file_sha256(path: Path) -> str:
    """Digest of the film as published, so the app can prove it holds the decoded bytes."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _plan_record(artifact: RenderArtifact, probe) -> dict:
    plan = artifact.encoding_plan
    # The stamp names an inode on this machine; it means nothing to the app.
    probe_record = {key: value for key, value in asdict(probe).items() if key != "stamp"}
    return {
        "encoding_plan": {
            **asdict(plan),
            "codec": plan.codec.value,
            "target_transfer": plan.target_transfer.value,
            "encoder_args": list(plan.encoder_args),
            "codec_substituted_from": (
                plan.codec_substituted_from.value if plan.codec_substituted_from else None
            ),
        },
        "probe": probe_record,
        "render_metrics": probe.render_metrics(plan),
        "encoder": plan.encoder,
        "music_mute_windows": artifact.music_mute_windows,
        "shot_times": artifact.shot_times,
        "film_parts": artifact.film_parts,
        "clips": artifact.clips,
        "degradations": artifact.degradations,
        "backend": artifact.backend,
        "shots_lessened": artifact.shots_lessened,
        "effects": artifact.effects,
    }


def release_freed_heap() -> bool:
    """Hand memory the process has freed but glibc still holds back to the system.

    Every thread that allocates gets its own malloc arena, and a freed frame buffer
    stays in that arena. A long-lived worker, whose thread pools come and go film
    after film, kept about 0.13 GB more after each one. Returns whether the C
    library offers the trim (glibc does; macOS and musl do not).
    """
    try:
        trim = ctypes.CDLL(None).malloc_trim
    except (AttributeError, OSError):
        return False
    trim(0)
    return True


class RenderJobs:
    def __init__(
        self, settings: WorkerSettings, renderer: Renderer, repository: JobRepository | None = None
    ):
        self.settings = settings
        self.renderer = renderer
        self.worker_id = uuid4()
        self.started_at = _now()
        scratch = settings.directory / "render-jobs"
        scratch.mkdir(parents=True, exist_ok=True, mode=0o700)
        _sweep(scratch, settings.retention_seconds)
        self.store = repository or MemoryJobRepository(
            settings.max_jobs,
            settings.retention_seconds,
            JobJournal(scratch / "records"),
        )
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="render")
        self._lock = threading.RLock()
        self._renders: dict[UUID, Future[None]] = {}
        self._controls: dict[UUID, RenderControl] = {}
        self._discarding: set[UUID] = set()
        self._closing = False
        # WHY: a hard kill cannot run cleanup, so the boot sweep above is the
        # only thing that ever removes a stranded session's downloaded originals.
        self._session = TemporaryDirectory(
            prefix="session-", dir=scratch, ignore_cleanup_errors=True
        )
        self.root = Path(os.path.realpath(self._session.name))

    def health(self) -> dict:
        from immich_memories import __version__
        from immich_memories.processing.remote_render_plan import RENDER_CONTRACT_VERSION

        capabilities = self._pool.submit(self.renderer.health).result()
        return capabilities | {
            "app_version": __version__,
            "contract_version": RENDER_CONTRACT_VERSION,
            "worker_id": str(self.worker_id),
            "started_at": self.started_at.isoformat(),
        }

    def submit(self, request: RenderRequest) -> JobStatus:
        self.cleanup()
        job_id = job_identity(request)
        material = request.model_dump(mode="json")
        # A resubmitted cut is recognised without ever storing the Immich key.
        material["immich"]["api_key"] = credential_fingerprint(
            request.immich.api_key.get_secret_value()
        )
        for name, account in request.immich.accounts.items():
            material["immich"]["accounts"][name]["api_key"] = credential_fingerprint(
                account.api_key.get_secret_value()
            )
        fingerprint = hashlib.sha256(json.dumps(material, sort_keys=True).encode()).hexdigest()
        with self._lock:
            if job_id in self._discarding:
                raise JobConflict(
                    "The previous render is still finishing; retry after it releases its workspace"
                )
            status, fresh = self.store.admit(self.job_status(job_id, request), fingerprint)
            if fresh:
                self._controls[job_id] = RenderControl()
                rendered = self._pool.submit(self._render, request, job_id)
                self._renders[job_id] = rendered
                rendered.add_done_callback(lambda _done: self._finished(job_id))
        return status

    def job_status(self, job_id: UUID, request: RenderRequest) -> JobStatus:
        """A just-admitted job, with the deadline its film's work needs.

        `job_timeout_seconds` is the least any job gets; a long film gets the budget the
        app also waits for, so the two give up on it together.
        """
        from immich_memories.processing.remote_render_budget import (
            pieces_of,
            render_budget_seconds,
        )

        content = sum(clip.end - clip.start for clip in request.plan.clips)
        effects = None if request.effects is None else dict(request.effects)
        return JobStatus(
            job_id=job_id,
            memory_key=request.memory_key,
            plan_digest=request.timing.sha256,
            worker_id=self.worker_id,
            submitted_at=_now(),
            deadline_seconds=render_budget_seconds(
                pieces_of(len(request.plan.clips), effects),
                content,
                floor=self.settings.job_timeout_seconds,
            ),
        )

    def directory(self, job_id: UUID) -> Path:
        # WHY realpath + startswith rather than Path.resolve().is_relative_to: the
        # same check, in the normalise-then-compare form CodeQL's path-injection
        # query recognises; the separator keeps a "session-x-evil" sibling out.
        root = str(self.root)
        path = os.path.realpath(os.path.join(root, str(job_id)))
        if not path.startswith(root + os.sep):
            raise ValueError("Job id resolves outside the worker workspace")
        return Path(path)

    def _render(self, request: RenderRequest, job_id: UUID) -> None:
        directory = self.directory(job_id)
        secrets = sorted(request_secrets(request), key=len, reverse=True)

        def clean(text: str) -> str:
            for secret in secrets:
                text = text.replace(secret, "[redacted]")
            return sanitize_error_message(text)[:500]

        def progress(phase: str, fraction: float, message: str) -> None:
            with self._lock:
                if job_id not in self._discarding:
                    self.store.update(
                        job_id,
                        phase=clean(phase),
                        progress=max(0, min(1, fraction)),
                        message=clean(message),
                    )

        try:
            with self._lock:
                if job_id in self._discarding:
                    return
                directory.mkdir(mode=0o700)
                self.store.update(job_id, state="running", started_at=_now())
            with self._controls[job_id]:
                try:
                    artifact = self.renderer.render(request, directory, progress)
                finally:
                    # The film's frame buffers are freed now; give their pages back.
                    release_freed_heap()
            self._publish(job_id, directory, artifact)
        except RenderStopped:
            # A deadline or a discard stopped it; the job is already closed and its
            # workspace is removed when the lane releases it (`_finished`).
            return
        except (
            Exception
        ) as exc:  # WHY: one failed job must not kill the worker or expose its Immich key.
            with self._lock:
                if job_id not in self._discarding:
                    self.store.update(
                        job_id,
                        state="failed",
                        phase="failed",
                        error=clean(str(exc)),
                        finished_at=_now(),
                    )
                    self.discard(job_id)

    def _publish(self, job_id: UUID, directory: Path, artifact: RenderArtifact) -> None:
        if not artifact.path.resolve().is_relative_to(directory.resolve()):
            raise ValueError("Renderer returned a file outside its job workspace")
        # One decode per film on this side: a renderer that already decoded
        # these bytes vouches for them, and only a changed file is decoded again.
        probe = validate_output(artifact.path, artifact.encoding_plan, verified=artifact.probe)
        with self._lock:
            if job_id in self._discarding:
                return
            if self.store.get(job_id).state != "running":
                raise RuntimeError("Job was already closed before its output arrived")
            os.link(artifact.path, directory / "film.mp4")
            self.store.update(
                job_id,
                state="ready",
                phase="complete",
                progress=1,
                message="Ready to retrieve",
                finished_at=_now(),
                output_sha256=file_sha256(artifact.path),
                **_plan_record(artifact, probe),
            )

    def output(self, job_id: UUID) -> tuple[Path, str | None]:
        """Claim the film once; return it with the SHA-256 recorded when it was published."""
        claimed = self.store.claim(job_id)
        return self.directory(job_id) / "film.mp4", claimed.output_sha256

    def discard(self, job_id: UUID) -> None:
        with self._lock:
            rendered = self._renders.get(job_id)
            if rendered is not None:
                # A deadline closes the job, not the native renderer using these files.
                self._discarding.add(job_id)
                # cancel() only helps a render that has not started. One that is running
                # holds the single lane until it is told to stop.
                if not rendered.cancel():
                    self._controls[job_id].stop()
                return
            shutil.rmtree(self.directory(job_id), ignore_errors=True)

    def _finished(self, job_id: UUID) -> None:
        with self._lock:
            self._renders.pop(job_id, None)
            self._controls.pop(job_id, None)
            if job_id in self._discarding:
                self._discarding.remove(job_id)
                self.discard(job_id)
            if self._closing and not self._renders:
                self._session.cleanup()

    def cleanup(self) -> None:
        with self._lock:
            for job_id in self.store.overdue(self.settings.job_timeout_seconds):
                deadline = self.store.get(job_id).deadline_seconds
                seconds = round(deadline or self.settings.job_timeout_seconds)
                self.store.update(
                    job_id,
                    state="failed",
                    phase="failed",
                    finished_at=_now(),
                    error=(
                        f"Render exceeded {seconds}s and was abandoned; "
                        "restart the worker if its lane stays busy"
                    ),
                )
                self.discard(job_id)
            for job_id in self.store.expire():
                self.discard(job_id)

    def close(self) -> None:
        # WHY: shutdown(wait=True) hangs forever behind a wedged ffmpeg, which is
        # exactly the job the timeout above already gave up on.
        with self._lock:
            self._closing = True
            self._pool.shutdown(wait=False, cancel_futures=True)
            if not self._renders:
                self._session.cleanup()


def _sweep(scratch: Path, retention_seconds: int) -> None:
    """Drop every session a previous process could not clean up, and stale records."""
    for entry in scratch.glob("session-*"):
        shutil.rmtree(entry, ignore_errors=True)
    records = scratch / "records"
    if not records.is_dir():
        return
    cutoff = datetime.now(UTC).timestamp() - retention_seconds
    for entry in records.iterdir():
        if entry.is_file() and entry.stat().st_mtime < cutoff:
            entry.unlink(missing_ok=True)
