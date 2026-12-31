"""Authenticated render handoff for an already selected film."""

from __future__ import annotations

import base64
import binascii
import hashlib
import logging
import math
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import UUID

import httpx
from packaging.version import InvalidVersion, Version

from immich_memories import __version__, operational_warnings
from immich_memories.generate import GenerationError, PreparedGeneration
from immich_memories.generate_delivery import safe_delivery_message
from immich_memories.generate_lost_shots import LostShots
from immich_memories.processing.assembly_config import AssemblyClip
from immich_memories.processing.encoding_plan import EncodingPlan, HdrTransfer, OutputCodec
from immich_memories.processing.film_timeline import ShotTimes
from immich_memories.processing.output_contract import (
    FileStamp,
    InvalidOutputArtifact,
    OutputProbe,
    check_output,
)
from immich_memories.processing.remote_render_budget import (
    STALL_SECONDS,
    StallGuard,
    pieces_of,
    render_budget_seconds,
)
from immich_memories.processing.remote_render_effects import PlayedFilm, film_as_drawn
from immich_memories.processing.remote_render_plan import (
    OLDEST_CONTRACT_VERSION,
    RENDER_CONTRACT_VERSION,
    build_render_request,
)
from immich_memories.processing.render_worker_abilities import (
    remember_abilities,
    say_it_draws_none,
)
from immich_memories.progress_text import Stage, coded

if TYPE_CHECKING:
    from immich_memories.config.models.render import RenderWorkerConfig
    from immich_memories.generate import GenerationParams
    from immich_memories.processing.timeline_preview import PlannedLayout

logger = logging.getLogger(__name__)
Progress = Callable[[str, float, str], None]

# WHY (#2780): a finished film a few percent off its preview is the same film. A
# ten-minute cut of 150 clips came back at 589 s against 604 s planned, every clip at
# its planned length, and failing it threw away a fourteen-minute render. A film shorter
# than its plan only warns: a lost shot already fails the cut check (`_validate_cut`).
# A film longer than this share of the plan is a different one, and it fails. Short
# films keep about a frame per clip (`_duration_slack`) as their floor.
FILM_LENGTH_MARGIN = 0.03
# The worker closes a keep-alive connection that sat idle past its timeout; a poll sent on
# it at that moment is reset before the worker reads it. A status read changes nothing on
# the worker, so it goes out again on a fresh connection; a worker that is really gone
# still fails on the last attempt.
_RESET_POLL = (httpx.ReadError, httpx.WriteError, httpx.RemoteProtocolError, httpx.ConnectError)
_POLL_ATTEMPTS = 3


def _which_side_to_update(health: dict[str, Any]) -> str | None:
    """The older of the two where they can't work together, None where they can.

    An older worker still makes films, down to `OLDEST_CONTRACT_VERSION`; the app sends it what
    it knows. An app can't tell what a newer worker expects.
    """
    contract, version = health.get("contract_version"), health.get("app_version")
    if contract == RENDER_CONTRACT_VERSION and version == __version__:
        return None
    try:
        theirs, worker, app = int(str(contract)), Version(str(version)), Version(__version__)
    except (InvalidVersion, ValueError):
        return "The render worker and the app run different versions: update the older one"
    if theirs < OLDEST_CONTRACT_VERSION:
        return "The render worker is too old for the app: update the render worker"
    if (theirs, worker) > (RENDER_CONTRACT_VERSION, app) or worker > app:
        return "The app is older than the render worker: update the app"
    return None


class RemoteRenderClient:
    """Own one worker connection; return a checked base film, staged for its one decode."""

    def __init__(self, settings: RenderWorkerConfig, *, client: httpx.Client | None = None):
        self.settings = settings
        self._owns_client = client is None
        self._http = client or httpx.Client(
            timeout=httpx.Timeout(min(60, settings.timeout_seconds)),
            follow_redirects=False,
            trust_env=False,
        )

    def __enter__(self) -> RemoteRenderClient:
        return self

    def __exit__(self, *exc: object) -> None:
        if self._owns_client:
            self._http.close()

    def _url(self, route: str) -> str:
        return f"{self.settings.worker_base_url}{route}"

    @property
    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.settings.worker_token}"}

    def _json(self, method: str, route: str, **kwargs) -> dict:
        response = self._http.request(
            method, self._url(route), headers=self._headers, follow_redirects=False, **kwargs
        )
        # The response body may echo a credential on an HTTP error; status alone is enough.
        if response.status_code >= 300:
            raise GenerationError(f"Render worker returned HTTP {response.status_code}")
        return response.json()

    def _safe_message(self, message: Exception | str, params: GenerationParams) -> str:
        result = safe_delivery_message(message, params.config)
        token = self.settings.worker_token
        return result.replace(token, "***") if token else result

    def health(self) -> dict:
        """Require a ready, compatible worker before sending any film metadata."""
        if not self.settings.enabled or not self.settings.worker_token.strip():
            raise GenerationError("Configure render.worker_base_url and render.worker_token")
        health = self._json("GET", "/health")
        if "app_version" not in health or "contract_version" not in health:
            # Another service answers /health too: the inference root without /render (#3212).
            raise GenerationError(
                "render.worker_base_url does not point at a render worker (does it end in /render?)"
            )
        if (too_far_apart := _which_side_to_update(health)) is not None:
            raise GenerationError(too_far_apart)
        if not health.get("ready"):
            reason = health.get("reason")
            raise GenerationError(
                f"Render worker is not ready: {reason}"
                if isinstance(reason, str) and reason
                else "Render worker is not ready"
            )
        return health

    def render(
        self,
        params: GenerationParams,
        output_path: Path,
        progress: Progress,
    ) -> PreparedGeneration:
        """Send the frozen cut, wait as long as its work needs, then retrieve it.

        The film stays staged: music is mixed into it there, and ``publish`` on
        the result decodes it once, or not at all when the worker's decode
        provably covers the same bytes.
        """
        staged = output_path.with_name(f".{output_path.stem}.receiving.mp4")
        # A received film that is returned, or that fails its check, stays on disk.
        keep_staged = False
        try:
            progress("worker_connect", 0.0, coded(Stage.RENDER_WORKER_CHECK))
            able = remember_abilities(self.settings, self.health())
            if params.config.effects.enabled and not able.draws_any:
                say_it_draws_none()
            request = build_render_request(params, able)
            deadline = time.monotonic() + _wait_budget(request, self.settings.timeout_seconds)
            status = self._json("POST", "/jobs", json=request)
            status = self._wait(params, request, status, deadline, progress)
            plan = _encoding_plan(status["encoding_plan"])
            clips = _assembly_clips(status["clips"], output_path.parent)
            windows = status.get("music_mute_windows")
            output_path.parent.mkdir(parents=True, exist_ok=True)
            digest, expected_digest = self._download(status["job_id"], staged, deadline, progress)
            progress("worker_check", 0.0, coded(Stage.RENDER_WORKER_FILM_CHECK))
            if expected_digest and expected_digest != digest:
                raise GenerationError("Render worker output does not match its digest")
            try:
                probe = check_output(staged, plan)
            except InvalidOutputArtifact:
                keep_staged = True
                raise
            warning, film = _validate_result(params, request, status, clips, probe, plan)
            logger.info("Render worker completed: %s, %.2fs", plan.encoder, probe.duration_seconds)
            for message in (*status.get("degradations", ()), *film.left_out):
                logger.warning(
                    "Render worker: %s",
                    self._safe_message(operational_warnings.render_warning(str(message)), params),
                )
            keep_staged = True
            return PreparedGeneration(
                path=output_path,
                staged_path=staged,
                verified=_worker_decode(status, probe, staged) if expected_digest else None,
                encoding_plan=plan,
                assembly_clips=film.clips,
                clips_analyzed=len(params.clips),
                clips_selected=len(clips),
                music_mute_windows=[tuple(window) for window in windows] if windows else None,
                shot_times=_reported_times(status),
                film_parts=list(status.get("film_parts") or ()),
                duration_warning=warning,
                lost_shots=LostShots(
                    len(params.clips), lessened=int(status.get("shots_lessened") or 0)
                ),
                render_metrics=probe.render_metrics(plan),
                render_backend=_reported_backend(status),
                effects_left_out=tuple(self._safe_message(one, params) for one in film.left_out),
            )
        except (httpx.HTTPError, ValueError, KeyError, TypeError, OSError) as exc:
            raise GenerationError(
                "Render worker failed: " + self._safe_message(exc, params)
            ) from None
        finally:
            if not keep_staged:
                staged.unlink(missing_ok=True)

    def _wait(self, params, request, status, deadline, progress) -> dict:
        job_id = str(UUID(status["job_id"]))
        stall = StallGuard(time.monotonic())
        while True:
            if (
                status["job_id"] != job_id
                or status["memory_key"] != request["memory_key"]
                or status["plan_digest"] != request["timing"]["sha256"]
            ):
                raise GenerationError("Render worker returned a different cut")
            report = self._report(params, status, progress)
            if status["state"] == "ready":
                return status
            if status["state"] not in {"queued", "running"}:
                error = self._safe_message(str(status.get("error") or status["state"]), params)
                raise GenerationError(f"Render worker failed: {error[:500]}")
            if stall.stalled(
                running=status["state"] == "running", progress=report, now=time.monotonic()
            ):
                minutes = round(STALL_SECONDS / 60)
                raise GenerationError(f"Render worker made no progress for {minutes} minutes")
            _check_deadline(deadline)
            time.sleep(min(0.5, max(0, deadline - time.monotonic())))
            status = self._status(job_id)

    def _status(self, job_id: str) -> dict:
        for _ in range(_POLL_ATTEMPTS - 1):
            try:
                return self._json("GET", f"/jobs/{job_id}")
            except _RESET_POLL:
                logger.info("Render worker poll reset; asking again on a fresh connection")
        return self._json("GET", f"/jobs/{job_id}")

    def _report(self, params, status: dict, progress: Progress) -> tuple[str, object, str]:
        """Pass the job's progress on; return what it reported, to tell a stall from a wait."""
        message = self._safe_message(str(status.get("message", "")), params)[:500]
        phase = status.get("phase")
        phase = (
            phase if phase in {"download", "extract", "assembly", "check", "done"} else "assembly"
        )
        if status["state"] == "queued":
            progress("worker_queue", 0.0, coded(Stage.RENDER_WORKER_QUEUE))
        else:
            progress(f"worker_{phase}", max(0, min(1, float(status.get("progress", 0)))), message)
        return phase, status.get("progress"), message

    def _download(
        self, job_id: str, path: Path, deadline: float, progress: Progress
    ) -> tuple[str, str | None]:
        """Write the worker's film to ``path``.

        Returns the SHA-256 of what was written and the one the worker sent with it.
        """
        progress("worker_download", 0.0, coded(Stage.RENDER_WORKER_DOWNLOAD))
        digest = hashlib.sha256()
        with self._http.stream(
            "GET",
            self._url(f"/jobs/{job_id}/output"),
            headers=self._headers,
            follow_redirects=False,
        ) as response:
            if response.status_code != 200:
                raise GenerationError(f"Render worker output returned HTTP {response.status_code}")
            total = int(response.headers.get("content-length", "0"))
            received = 0
            announced = _announced_sha256(response.headers.get("repr-digest"))
            with path.open("wb") as handle:
                for chunk in response.iter_bytes(1024 * 1024):
                    _check_deadline(deadline)
                    handle.write(chunk)
                    digest.update(chunk)
                    received += len(chunk)
                    progress(
                        "worker_download" if total > 0 else "worker_transfer",
                        min(1.0, received / total) if total > 0 else 0.0,
                        coded(Stage.RENDER_WORKER_BYTES, done=received, total=total)
                        if total > 0
                        else coded(Stage.RENDER_WORKER_BYTES_OPEN, done=received),
                    )
        return digest.hexdigest(), announced


def _announced_sha256(header: str | None) -> str | None:
    """The hex SHA-256 in a ``Repr-Digest: sha-256=:<base64>:`` header, if it names one."""
    for member in (header or "").split(","):
        name, _, value = member.strip().partition("=")
        if name != "sha-256":
            continue
        if len(value) < 2 or not value.startswith(":") or not value.endswith(":"):
            raise GenerationError("Render worker sent an unreadable digest")
        try:
            return base64.b64decode(value[1:-1], validate=True).hex()
        except binascii.Error as exc:
            raise GenerationError("Render worker sent an unreadable digest") from exc
    return None


def _worker_decode(status: dict, probe: OutputProbe, staged: Path) -> OutputProbe | None:
    """The worker's decode, stamped for the file here, whose digest matched the worker's."""
    frames = (status.get("probe") or {}).get("decoded_frames")
    if isinstance(frames, bool) or not isinstance(frames, int) or frames <= 0:
        return None
    return replace(probe, decoded_frames=frames, stamp=FileStamp.of(staged))


def _wait_budget(request: dict, configured: float) -> float:
    """The wait this film's work needs, never less than ``render.timeout_seconds``."""
    clips = request["plan"]["clips"]
    content = sum(clip["end"] - clip["start"] for clip in clips)
    pieces = pieces_of(len(clips), request.get("effects"))
    return render_budget_seconds(pieces, content, floor=configured)


def _check_deadline(deadline: float) -> None:
    if time.monotonic() >= deadline:
        raise GenerationError("Render worker timed out")


def _encoding_plan(record: dict) -> EncodingPlan:
    fields: dict[str, Any] = record | {
        "codec": OutputCodec(record["codec"]),
        "target_transfer": HdrTransfer(record["target_transfer"]),
        "encoder_args": tuple(record["encoder_args"]),
        "codec_substituted_from": OutputCodec(record["codec_substituted_from"])
        if record.get("codec_substituted_from")
        else None,
    }
    return EncodingPlan(**fields)


def _assembly_clips(records: list[dict], directory: Path) -> tuple[AssemblyClip, ...]:
    # Music consumes metadata only. Cleanup must never mistake the final film for a source.
    return tuple(
        AssemblyClip(
            path=directory / ".remote-sources" / str(UUID(record["asset_id"])),
            asset_id=str(UUID(record["asset_id"])),
            duration=float(record["duration"]),
            is_photo=record["is_photo"],
            date=record.get("date"),
            # The plan's joins read the capture time the render read (#3212).
            captured_at=record.get("captured_at"),
            llm_emotion=record.get("llm_emotion"),
            latitude=record.get("latitude"),
            longitude=record.get("longitude"),
            location_name=record.get("location_name"),
        )
        for record in records
    )


def expected_film(
    params: GenerationParams, request: dict, directory: Path
) -> tuple[tuple[AssemblyClip, ...], float, float, float]:
    """The clips, longest length, frame rate and planned length the worker is expected to return for ``request``.

    Read the way the worker reads them (clip dates, places, photo or motion, the film's
    rate from its footage) before it has drawn a frame. The film's music is made for it
    before the render (`generate_music_first`).
    """
    from immich_memories.processing.ffmpeg_prober import film_frame_rate
    from immich_memories.processing.planned_clips import planned_clips

    clips = planned_clips(params, request["plan"]["clips"], directory)
    source_rates = {clip.asset.id: clip.fps for clip in params.clips}
    rates = {
        clip.path: rate for clip in clips if (rate := source_rates.get(clip.asset_id, 0.0)) > 0
    }
    fps = film_frame_rate(clips, rates.get)
    # Music made for the longest film the length check accepts covers whichever arrives.
    expected = _expected_duration(params, request, clips)
    _, longest = film_length_bounds(expected, clips)
    return tuple(clips), longest, float(fps), expected


def planned_layout(params: GenerationParams, request: dict, clips) -> PlannedLayout:
    """Where each of ``clips`` cuts in, on the film the worker is expected to return."""
    from immich_memories.processing.timeline_preview import preview_layout

    timeline, titles = _preview_inputs(params, request, clips)
    return preview_layout(
        list(clips),
        timeline,
        titles,
        params.transition,
        params.transition_duration,
        request["plan"].get("shared_slots", ()),
    )


def film_length_bounds(expected: float, clips, beat: float = 0.0) -> tuple[float, float]:
    """The shortest and longest film the worker may return for a planned ``expected`` length.

    ``beat`` is the music's beat when the cuts were moved onto it: up to one more either way.
    """
    tolerance = max(_duration_slack(clips), expected * FILM_LENGTH_MARGIN) + max(0.0, beat)
    return max(0.0, expected - tolerance), expected + tolerance


def check_film_length(actual: float, expected: float, clips, beat: float = 0.0) -> str | None:
    """Accept a film no longer than its margin past the plan; fail a longer one.

    Returns a warning, naming both lengths, for a film past frame rounding either way:
    a shorter film is kept however short, since its shots were checked (#2780, #3212).
    """
    _, longest = film_length_bounds(expected, clips, beat)
    if actual > longest:
        raise GenerationError(
            f"Render worker changed the film duration: {actual:.1f}s against "
            f"the {expected:.1f}s planned"
        )
    if math.isclose(actual, expected, abs_tol=_duration_slack(clips) + max(0.0, beat)):
        return None
    return operational_warnings.coded(
        "worker_length_off",
        actual=f"{actual:.1f}",
        expected=f"{expected:.1f}",
        delta=f"{actual - expected:+.1f}",
    )


def _validate_result(params, request, status, clips, probe, plan) -> tuple[str | None, PlayedFilm]:
    """Refuse a film that is not the cut asked for, or not its effects; the warnings of one a
    little off it, and the film as it plays."""
    from immich_memories.generate_shot_layout import shot_layout
    from immich_memories.generate_timeline import validate_final_duration

    _validate_cut(request, clips)
    _validate_encoding(request["output"], probe, plan)
    folder = clips[0].path.parent.parent
    film = film_as_drawn(params, request, status, clips, folder) or PlayedFilm(clips, request)
    expected = _expected_duration(params, film.cut, film.clips)
    beat = float(request["plan"].get("beat_period", 0.0))  # the cuts were moved onto it
    warning = check_film_length(probe.duration_seconds, expected, film.clips, beat)
    if warning:
        logger.warning("%s", operational_warnings.render_warning(warning))
    for start, end in status.get("music_mute_windows") or ():
        if not (
            math.isfinite(start)
            and math.isfinite(end)
            and 0 <= start < end <= probe.duration_seconds + 0.1
        ):
            raise GenerationError("Render worker returned an invalid audio window")
    longer = max(0.0, film.cut["plan"].get("extra_seconds", 0.0))
    if params.target_duration_seconds is not None and params.shot_layout is None:
        # Shots that share a screen play past the longest one: the budget has room for that.
        params = replace(params, shot_layout=shot_layout(params))
    budget = validate_final_duration(
        params, probe.duration_seconds, _map_extra(params, film.cut, film.clips) + longer
    )
    said = operational_warnings.JOINER.join(note for note in (warning, budget) if note) or None
    return said, film


def _preview_inputs(params, request, clips):
    from immich_memories.generate_settings import build_title_settings
    from immich_memories.processing.assembly_config import TitleScreenSettings
    from immich_memories.processing.editorial_timing import read_editorial_timeline

    timeline = read_editorial_timeline(request["timing"])
    # What the film's groups take past the cut is on top of its budget, as in the render.
    extra = max(0.0, request["plan"].get("extra_seconds", 0.0))
    timeline = replace(timeline, content_budget=timeline.content_budget + extra)
    frozen = replace(params, timeline_plan=timeline)
    if frozen.privacy_mode:
        from immich_memories.generate_render import anonymized_params

        # Returned clips already carry relocated coordinates; transform only the title inputs.
        frozen = anonymized_params(frozen)
    titles = build_title_settings(frozen, frozen.config, list(clips)) or TitleScreenSettings(
        enabled=False,
        divider_mode="none",
        show_month_dividers=False,
        show_location_cards=False,
    )
    return timeline, titles


def _map_extra(params, request, clips) -> float:
    from immich_memories.processing.timeline_preview import preview_map_extra

    timeline, titles = _preview_inputs(params, request, clips)
    return preview_map_extra(list(clips), timeline, titles, request["plan"].get("shared_slots", ()))


def _duration_slack(clips) -> float:
    """How far a worker's film may run from the preview: about a frame per clip."""
    return max(0.25, len(clips) / 30)


def _expected_duration(params, request, clips) -> float:
    from immich_memories.processing.timeline_preview import preview_timeline

    timeline, titles = _preview_inputs(params, request, clips)
    _, duration = preview_timeline(
        list(clips),
        timeline,
        titles,
        params.transition,
        params.transition_duration,
        # Shots that share a slot play at once (#2468).
        request["plan"].get("shared_slots", ()),
    )
    return duration


def _validate_cut(request, clips) -> None:
    expected_ids = [clip["asset_id"] for clip in request["plan"]["clips"]]
    if [clip.asset_id for clip in clips] != expected_ids:
        raise GenerationError("Render worker changed the selected clips")
    for clip, chosen in zip(clips, request["plan"]["clips"], strict=True):
        if not math.isclose(clip.duration, chosen["end"] - chosen["start"], abs_tol=0.07):
            raise GenerationError("Render worker changed a selected interval")


def _validate_encoding(output, probe, plan) -> None:
    from immich_memories.processing.output_canvas import resolve_output_canvas

    canvas = resolve_output_canvas(
        resolution=output["resolution"],
        orientation=output["orientation"],
        configured_resolution=(1920, 1080),
        clips=[],
    )
    if (probe.width, probe.height) != (canvas.width, canvas.height):
        raise GenerationError("Render worker changed the output canvas")
    if plan.container != "mp4":
        raise GenerationError("Render worker returned an unexpected output format")
    expected_codec = output["codec"]
    if plan.codec.value != expected_codec and (
        output["codec_policy"] == "strict"
        or plan.codec_substituted_from != OutputCodec(expected_codec)
    ):
        raise GenerationError("Render worker changed the requested codec")
    hdr_mode = output["hdr_mode"]
    if (hdr_mode == "hdr" and not plan.hdr) or (hdr_mode == "sdr" and plan.hdr):
        raise GenerationError("Render worker changed the requested dynamic range")


def _reported_times(status: dict) -> ShotTimes:
    """When the worker's film plays each shot; empty from a worker too old to say."""
    return {
        str(asset_id): (float(start), float(held))
        for asset_id, (start, held) in (status.get("shot_times") or {}).items()
    }


def _reported_backend(status: dict) -> str | None:
    """The worker's encoder family, when it names one this app knows; older workers don't."""
    from immich_memories.processing.hardware import HWAccelBackend

    reported = status.get("backend")
    known = {backend.value for backend in HWAccelBackend}
    return reported if isinstance(reported, str) and reported in known else None
