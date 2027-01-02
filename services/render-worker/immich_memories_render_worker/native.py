"""Use the application's existing renderer on whichever GPU this host has."""

from collections.abc import Callable
from functools import partial

from immich_memories.config.models.render import RenderWorkerConfig
from immich_memories.generate_dynamic import drawn_effects
from immich_memories.processing.hardware import get_ffmpeg_encoder
from immich_memories.processing.hardware_detection import detect_hardware_acceleration
from immich_memories.route_map.names import ROUTE_TILTED
from immich_memories_render_worker.film_effects import effects_report, shots_of, shows_the_cut
from immich_memories_render_worker.settings import HardwareBackend

# Title kernel backends that run on a GPU; "CPU" is the library's own fallback.
_GPU_TITLES = frozenset({"CUDA", "Vulkan", "Metal"})


def title_kernel_backend() -> str | None:
    """The backend the title kernels start on here, as the app's renderer reports it."""
    from immich_memories.titles.generator import TitleScreenConfig
    from immich_memories.titles.rendering_service import RenderingService

    return RenderingService(TitleScreenConfig()).backend


def gpu_capabilities(backend: HardwareBackend = "auto") -> dict:
    """Probe working encoders and the title kernel backend on the render thread."""
    hardware = detect_hardware_acceleration(backend)
    encoders = [
        get_ffmpeg_encoder(hardware, codec)[0]
        for codec, works in (
            ("h264", hardware.supports_h264_encode),
            ("h265", hardware.supports_h265_encode),
        )
        if works
    ]
    titles = title_kernel_backend()
    machine = _effects_machine(backend)
    effects = drawn_effects()
    # The tilted view uses the same kernel library as titles.
    if machine != "gpu" or titles not in _GPU_TITLES:
        effects = effects - {ROUTE_TILTED}
    return {
        "titles": titles,
        "encoders": encoders,
        "backend": hardware.backend.value,
        "fallback_from": hardware.fallback_from,
        # The app plans a film's effects for the machine that draws them.
        "effects": sorted(effects),
        "effects_machine": machine,
    }


def _effects_machine(backend: HardwareBackend) -> str:
    """Whether a graphics chip works on the film's frames here, or the processor."""
    from immich_memories.analysis.dynamic.cost import has_graphics_chip
    from immich_memories.config import Config

    config = Config()
    config.render = RenderWorkerConfig()
    config.hardware.enabled = True
    config.hardware.backend = backend
    return "gpu" if has_graphics_chip(config) else "cpu"


def _wanted_encoder(request, capabilities: dict) -> str | None:
    """The hardware encoder this host has for the request's codec, or None."""
    family = "h264" if request.output.codec == "h264" else "hevc"
    return next((e for e in capabilities.get("encoders", ()) if e.startswith(f"{family}_")), None)


class NativeRenderer:
    """GPU policy is fixed by the worker, never selected in a job request."""

    def __init__(
        self,
        *,
        backend: HardwareBackend = "auto",
        capabilities: Callable[[], dict] | None = None,
    ):
        self._backend = backend
        self._capabilities = capabilities or partial(gpu_capabilities, backend)

    def health(self) -> dict:
        """Report whether the card is doing the work, separately from being able to render.

        Measured on one cluster node, same cut, same reader, 2026-09-14: NVENC
        219 s against libx264 258 s. The card is worth about 1.65x on the encode
        stage and about 15% of the render, because fetching the originals is
        roughly half of it. A worker that cannot open NVENC is therefore 15%
        slower, which is a degradation to report, not a reason to refuse a film.
        """
        capabilities = self._capabilities()
        pin = capabilities.pop("fallback_from", "")
        health = capabilities | {
            "ready": True,
            "accelerated": capabilities["titles"] in _GPU_TITLES and bool(capabilities["encoders"]),
        }
        # A named backend this host can't encode with is a deployment mistake, but the
        # films still render on whatever does; the reason reaches the app's preflight.
        if pin:
            backend = capabilities.get("backend", "none")
            using = "in software" if backend == "none" else f"with {backend} instead"
            health["reason"] = (
                f"hardware_backend is {pin}, which does not encode here; encoding {using}"
            )
        return health

    def render(self, request, directory, progress):
        """Fetch the selected sources directly and render without selecting or uploading."""
        from immich_memories.db import open_store
        from immich_memories.generate import generate_memory
        from immich_memories.operational_warnings import render_warnings
        from immich_memories.processing.output_contract import DecodeCheck
        from immich_memories.tracking import RunTracker
        from immich_memories_render_worker.access import render_client
        from immich_memories_render_worker.admission import job_identity
        from immich_memories_render_worker.native_plan import generation_params
        from immich_memories_render_worker.renderer import RenderArtifact

        # A probe that found no encoder (a card busy for a moment) must not decide
        # every later job of this long-lived process.
        detect_hardware_acceleration(self._backend, retry_missed=True)
        capabilities = self.health()
        wanted = _wanted_encoder(request, capabilities)
        degradations = _capability_degradations(capabilities, wanted)
        with render_client(request) as client:
            client.ride_out_outages(_outage_watch(progress))
            params = generation_params(
                request,
                directory,
                client,
                progress,
                backend=self._backend,
            )
            tracker = RunTracker(
                str(job_identity(request)),
                store=open_store(params.config),
                capture_system=False,
            )
            result = generate_memory(params, run_tracker=tracker, defer_finalization=True)
        # A shared slot (#2468) is one shot of the film and its shots are the cut's.
        shots = shots_of(result.assembly_clips)
        actual_ids = [clip.asset_id for clip in shots]
        requested_ids = [str(clip.asset_id) for clip in request.plan.clips]
        drawn = result.drawn_effects
        if drawn is not None:
            # Effects show the cut's shots in an order of their own, which the app checks against
            # the plan. It lays the film out from the shots as they were prepared.
            shots = list(drawn.shots)
        if not shows_the_cut(result.assembly_clips, requested_ids, in_order=drawn is None):
            # A source that could not be prepared leaves a local film shorter (#2679); the
            # worker returns only the cut it was asked for, and the client renders locally.
            left = [asset_id for asset_id in requested_ids if asset_id not in actual_ids]
            if result.lost_shots.missing:
                raise RuntimeError(render_warnings(result.lost_shots.warnings())[0])
            raise RuntimeError(f"Renderer changed the selected cut (left: {left}); output withheld")
        plan = result.encoding_plan
        if wanted is not None and plan.encoder != wanted:
            degradations.append(f"encoded with {plan.encoder} instead of {wanted}")
        # The worker's one decode of this film; the job publisher reuses it.
        probe = result.publish(
            DecodeCheck(
                encode_seconds=result.encode_seconds,
                progress=lambda message: progress("check", 1.0, message),
            )
        )
        tracker.complete_artifact(
            result.path,
            probe,
            [],
            clips_analyzed=result.clips_analyzed,
            clips_selected=result.clips_selected,
        )
        return RenderArtifact(
            result.path,
            plan,
            probe=probe,
            music_mute_windows=result.music_mute_windows,
            shot_times=result.shot_times,
            film_parts=result.film_parts,
            clips=tuple(
                {
                    "asset_id": clip.asset_id,
                    "duration": clip.duration,
                    "is_photo": clip.is_photo,
                    "date": clip.date,
                    # The joins `smart` drew read the capture time, not just its day.
                    "captured_at": clip.captured_at,
                    "llm_emotion": clip.llm_emotion,
                    "latitude": clip.latitude,
                    "longitude": clip.longitude,
                    "location_name": clip.location_name,
                }
                for clip in shots
            ),
            degradations=tuple(degradations),
            backend=capabilities.get("backend"),
            shots_lessened=result.lost_shots.lessened,
            effects=effects_report(request, result),
        )


def _outage_watch(progress):
    """The wait for an Immich that is away while the cut's pictures are looked up.

    The render sets its own once it starts (`generate_lost_shots.riding_out_outages`).
    """
    from immich_memories.api.outage import OutageWatch
    from immich_memories.processing.render_control import check_render_stopped
    from immich_memories.progress_text import Stage, coded

    def announce(waited: int, limit: int) -> None:
        progress("download", 0.0, coded(Stage.IMMICH_WAITING, waited=waited, limit=limit))

    return OutageWatch(check_stopped=check_render_stopped, announce=announce)


def _capability_degradations(capabilities: dict, wanted: str | None) -> list[str]:
    reported = [capabilities["reason"]] if capabilities.get("reason") else []
    if capabilities.get("titles") not in _GPU_TITLES:
        reported.append(f"title screens rendered on {capabilities.get('titles') or 'unknown'}")
    if wanted is None:
        reported.append("no hardware encoder for this codec on this host")
    elif wanted not in capabilities.get("encoders", ()):
        reported.append(f"{wanted} is not available on this host")
    return reported
