"""Multi-provider music generation pipeline.

Orchestrates music generation and optional stem separation:
1. ACE-Step — generation in direct-library or API mode
2. MusicGen — generation behind ACE-Step in the fallback chain, and remote
   Demucs stems

Stem separation is decoupled from generation via the StemSeparator protocol:
- DemucsLocalBackend: in-process, no server needed (Apple Silicon / CUDA / CPU)
- MusicGenBackend: remote API with Demucs endpoint
- Auto-detected: if demucs package is installed, uses local; otherwise MusicGen API
"""

from __future__ import annotations

import logging
import math
import secrets
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from immich_memories.audio.generated_audio import validate_generated_audio
from immich_memories.audio.generators.base import (
    GenerationFailure,
    GenerationRequest,
    GenerationResult,
    MusicGenerator,
    StemSeparator,
)
from immich_memories.audio.mastering import master_music_track
from immich_memories.audio.music_generator_models import (
    GeneratedMusic,
    MusicGenerationResult,
    MusicStems,
    VideoTimeline,
)
from immich_memories.audio.quiet_part import play_quiet_part
from immich_memories.audio.song_loop import cut_track, loop_track, plays_for
from immich_memories.audio.song_map import record_song_map
from immich_memories.audio.style_gate import StyleGate
from immich_memories.progress_text import Stage, coded

if TYPE_CHECKING:
    from immich_memories.audio.mood_analyzer import VideoMood
    from immich_memories.audio.music_brief import BriefChoices, MusicBrief
    from immich_memories.audio.score_shape import FilmShape
    from immich_memories.audio.track_quality import TrackQuality

logger = logging.getLogger(__name__)


class MusicPipeline:
    """Music generation pipeline with ordered-backend fallback support.

    Tries every configured generator in order, so a backend that is enabled but
    failing costs the run its first choice rather than its music. Stem
    separation is decoupled via local Demucs or the MusicGen API.
    """

    def __init__(
        self,
        generators: list[MusicGenerator],
        stem_separator: StemSeparator | None = None,
    ):
        self._generators = generators
        self._stem_separator = stem_separator

    async def __aenter__(self):
        for gen in self._generators:
            await gen.__aenter__()
        sep = self._stem_separator
        if sep and sep not in self._generators and hasattr(sep, "__aenter__"):
            await sep.__aenter__()
        return self

    async def __aexit__(self, *args):
        for gen in self._generators:
            await gen.__aexit__(*args)
        sep = self._stem_separator
        if sep and sep not in self._generators and hasattr(sep, "__aexit__"):
            await sep.__aexit__(*args)

    async def generate_music_for_video(
        self,
        timeline: VideoTimeline,
        output_dir: Path,
        num_versions: int = 3,
        progress_callback: Any | None = None,
        crossfade_duration: float = 2.0,
        hemisphere: str = "north",
        memory_type: str | None = None,
        photo_cadence_seconds: float | None = None,
        *,
        mood_detail: VideoMood | None = None,
        style_gate: StyleGate | None = None,
        quality_gate: Callable[[Path], TrackQuality | None] | None = None,
        brief: BriefChoices | None = None,
        film_shape: FilmShape | None = None,
    ) -> MusicGenerationResult:
        """Generate music using the first available backend, with fallback.

        ``mood_detail`` carries the reader's full music judgment (energy, tempo,
        genre yields) to backends that can use richer prompts than a bare mood
        word. ``quality_gate`` makes the call generate one version: the take's full
        mix is scored and the score logged for diagnosis, never acted on, and
        stems are separated for that take. Without it the loop generates every
        version and separates stems for each, which is what the UI preview needs.
        """
        output_dir.mkdir(parents=True, exist_ok=True)

        scenes = timeline.build_scenes(hemisphere=hemisphere)
        total_duration = timeline.music_duration
        primary_mood = scenes[0]["mood"] if scenes else "calm"

        logger.info(
            "Pipeline: %d scenes, %.1fs of music, %d versions",
            len(scenes),
            total_duration,
            num_versions,
        )

        if quality_gate is not None:
            return await self._generate_gated(
                timeline=timeline,
                scenes=scenes,
                total_duration=total_duration,
                primary_mood=primary_mood,
                output_dir=output_dir,
                progress_callback=progress_callback,
                crossfade_duration=crossfade_duration,
                memory_type=memory_type,
                photo_cadence_seconds=photo_cadence_seconds,
                mood_detail=mood_detail,
                style_gate=style_gate,
                quality_gate=quality_gate,
                brief=brief,
                film_shape=film_shape,
            )

        versions: list[GeneratedMusic] = []

        for i in range(num_versions):
            logger.info(f"Generating version {i + 1}/{num_versions}")

            made = await self._generate_full_mix(
                scenes=scenes,
                primary_mood=primary_mood,
                total_duration=total_duration,
                must_play_for=timeline.must_play_for,
                output_dir=output_dir,
                crossfade_duration=crossfade_duration,
                memory_type=memory_type,
                photo_cadence_seconds=photo_cadence_seconds,
                mood_detail=mood_detail,
                style_gate=style_gate,
                brief=brief,
                film_shape=film_shape,
                candidate_index=i,
                num_versions=num_versions,
                progress_callback=progress_callback,
            )
            if made is None:
                backend_names = ", ".join(g.name for g in self._generators)
                logger.error(
                    "All music backends failed for version %d/%d (tried: %s)",
                    i + 1,
                    num_versions,
                    backend_names,
                )
                continue

            result, request = made
            stems = await self._try_separate_stems(result, request, progress_callback, i)

            versions.append(
                GeneratedMusic(
                    full_mix=result.audio_path,
                    stems=stems,
                    duration=total_duration,
                    prompt=result.prompt,
                    mood=primary_mood,
                    cuts_follow=result.cuts_follow,
                    brief=_followed(result, request),
                )
            )

        if not versions:
            raise RuntimeError("All music generation backends failed for all versions")

        return MusicGenerationResult(
            versions=versions,
            timeline=timeline,
            mood=primary_mood,
        )

    async def _generate_gated(
        self,
        timeline: VideoTimeline,
        scenes: list[dict[str, Any]],
        total_duration: float,
        primary_mood: str,
        output_dir: Path,
        progress_callback: Any | None,
        crossfade_duration: float,
        memory_type: str | None,
        photo_cadence_seconds: float | None,
        mood_detail: VideoMood | None,
        style_gate: StyleGate | None,
        quality_gate: Callable[[Path], TrackQuality | None],
        brief: BriefChoices | None,
        film_shape: FilmShape | None,
    ) -> MusicGenerationResult:
        """One take, scored for the log; a flagged score never regenerates (#2702)."""

        made = await self._generate_full_mix(
            scenes=scenes,
            primary_mood=primary_mood,
            total_duration=total_duration,
            must_play_for=timeline.must_play_for,
            output_dir=output_dir,
            crossfade_duration=crossfade_duration,
            memory_type=memory_type,
            photo_cadence_seconds=photo_cadence_seconds,
            mood_detail=mood_detail,
            style_gate=style_gate,
            brief=brief,
            film_shape=film_shape,
            candidate_index=0,
            num_versions=1,
            progress_callback=progress_callback,
        )
        if made is None:
            raise RuntimeError("All music generation backends failed for all versions")

        result, request = made
        quality = quality_gate(result.audio_path)
        logger.info(
            "Generated music scored %s",
            "no verdict"
            if quality is None
            else f"periodicity={quality.periodicity:.2f} "
            f"spikiness={quality.spikiness:.2f} flagged={quality.flagged}",
        )
        stems = await self._try_separate_stems(result, request, progress_callback, 0)

        versions = [
            GeneratedMusic(
                full_mix=result.audio_path,
                stems=stems,
                duration=total_duration,
                prompt=result.prompt,
                mood=primary_mood,
                cuts_follow=result.cuts_follow,
                brief=_followed(result, request),
            )
        ]

        return MusicGenerationResult(
            versions=versions,
            timeline=timeline,
            mood=primary_mood,
            selected_version=0,
        )

    async def _generate_full_mix(
        self,
        *,
        scenes: list[dict[str, Any]],
        primary_mood: str,
        total_duration: float,
        must_play_for: float,
        output_dir: Path,
        crossfade_duration: float,
        memory_type: str | None,
        photo_cadence_seconds: float | None,
        mood_detail: VideoMood | None,
        style_gate: StyleGate | None = None,
        brief: BriefChoices | None = None,
        film_shape: FilmShape | None = None,
        candidate_index: int,
        num_versions: int,
        progress_callback: Any | None,
    ) -> tuple[GenerationResult, GenerationRequest] | None:
        """One mastered full-length mix (and its request), pre-stem.

        The film gets one song, from the first backend that can make it. A song shorter than
        the film loops onto itself; two different takes are never joined, because the change
        of instruments and tempo is heard (#3272). The result is mastered once, so stems and
        ducking see a balanced track.
        """
        seed = secrets.randbelow(_SEED_RANGE)
        request = GenerationRequest(
            prompt=primary_mood,
            scenes=scenes,
            duration_seconds=math.ceil(total_duration),
            variation_index=candidate_index,
            crossfade_duration=crossfade_duration,
            output_dir=output_dir,
            memory_type=memory_type,
            photo_cadence_seconds=photo_cadence_seconds,
            mood_detail=mood_detail,
            style_gate=style_gate or StyleGate(),
            seed=seed,
            brief=brief.draw(seed) if brief else None,
            film_shape=film_shape,
        )
        progress = _VersionProgress(progress_callback, candidate_index)
        for gen in self._generators:
            if not await _is_ready(gen, progress):
                continue
            take = _past_the_end(request, gen.max_take_seconds)
            made = await _run(gen, take, progress)
            if made is not None:
                made = _to_film_length(made, take, total_duration, must_play_for)
                made.audio_path = master_music_track(
                    made.audio_path, output_dir / f"mastered_version_{candidate_index}.wav"
                )
                _record_map(made, output_dir / f"song_map_v{candidate_index}.json")
                made.cuts_follow = gen.cuts_follow
                return made, request
        return None

    async def _try_separate_stems(
        self,
        result: GenerationResult,
        request: GenerationRequest,
        progress_callback: Any | None,
        version_idx: int,
    ) -> MusicStems | None:
        """Separate stems using any StemSeparator (local Demucs or MusicGen API)."""
        if self._stem_separator is None:
            return None

        def _progress(status, progress, detail):
            if progress_callback:
                scaled = 80 + progress * 0.2
                # The separator's own status words nothing a reader can translate.
                progress_callback(version_idx, coded(Stage.MUSIC_STEMS), scaled, detail)

        try:
            _progress(coded(Stage.MUSIC_STEMS), 0, None)
            if not await self._stem_separator.is_available():
                logger.warning("Stem separator unavailable, skipping")
                return None

            # WHY a directory per version: Demucs writes fixed stem filenames
            # (vocals.wav, drums.wav...), so three versions separating into one
            # directory left one set of stems belonging to whichever finished
            # last, silently attributed to all three.
            stem_dir = request.output_dir / f"version_{version_idx}"
            stem_dir.mkdir(parents=True, exist_ok=True)

            logger.info(f"Separating stems with {self._stem_separator.name}")
            return await self._stem_separator.separate_stems(
                result.audio_path,
                output_dir=stem_dir,
                progress_callback=_progress,
            )

        except Exception:
            # WHY broad: same reasoning as the backend chain — stems are a
            # bonus, and no way of failing to produce them should cost the
            # music that was already generated.
            # No exc_info, for the same reason as the backend chain above.
            logger.warning("Stem separation failed; continuing without stems")
            return None


# A song is asked this much longer than the film: it ends on an outro and then silence, which
# fall past the last frame, where the mix cuts and fades it.
_PAST_THE_END_SECONDS = 8


def _followed(result: GenerationResult, request: GenerationRequest) -> MusicBrief | None:
    """The film's brief when the backend that made the song was asked for it."""
    if request.brief is None or not result.metadata.get("music_brief"):
        return None
    return replace(request.brief, service_note=result.metadata.get("service_note", ""))


def _to_film_length(
    made: GenerationResult, take: GenerationRequest, total_duration: float, must_play_for: float
) -> GenerationResult:
    """The song at ``total_duration``, looped only when it ends before the film does.

    ``must_play_for`` is where the film is planned to end; the rest is room for a longer one,
    where the song's own ending plays on. A song shaped to the film has its outro over the
    film's last seconds, so it only has to reach that.
    """
    output = take.output_dir / f"film_length_{take.variation_index}.wav"
    seconds = plays_for(made.audio_path)
    if seconds >= (made.metadata.get("ending_from") or must_play_for):
        cut_track(made.audio_path, total_duration, output)
    else:
        logger.log(
            # A backend asked for all it makes is no surprise; a song that stopped early is.
            logging.INFO if take.duration_seconds < total_duration else logging.WARNING,
            "%s was asked for %d s and its song ends after %.0f s: it loops to cover the film",
            made.backend_name,
            take.duration_seconds,
            seconds,
        )
        loop_track(made.audio_path, total_duration, output)
        made = replace(made, metadata=made.metadata | {"looped": True})
    return replace(made, audio_path=output, duration_seconds=total_duration)


def _record_map(made: GenerationResult, destination: Path) -> None:
    """Map the bars and sections of a take that could have a score (Flash's, on any route)."""
    if "score_path" not in made.metadata:
        return
    record_song_map(
        made.audio_path,
        made.metadata["score_path"],
        destination,
        looped=made.metadata.get("looped", False),
    )
    if score := made.metadata["score_path"]:
        play_quiet_part(made.audio_path, Path(score))


def _past_the_end(film: GenerationRequest, longest: int | None) -> GenerationRequest:
    """The film's request, asked to run past its end, within what the backend makes."""
    length = film.duration_seconds + _PAST_THE_END_SECONDS
    if longest is not None:
        length = min(length, longest)
    return replace(film, duration_seconds=length, duration_limit_seconds=length)


# A film's seed leaves room for its versions to step from it without wrapping.
_SEED_RANGE = 2**30


class _VersionProgress:
    """Progress for one candidate version, scaled to the generation share."""

    def __init__(self, callback: Any | None, version_idx: int):
        self._callback = callback
        self._version_idx = version_idx

    def __call__(self, status: str, progress: float, detail: Any) -> None:
        if self._callback:
            self._callback(self._version_idx, status, progress * 0.8, detail)


def _why(exc: Exception) -> str:
    """The reason a backend failed, safe for a log: no URL, no key, no config value."""
    import httpx

    if isinstance(exc, httpx.HTTPStatusError):
        return f"HTTP {exc.response.status_code}"
    if isinstance(exc, httpx.HTTPError):
        return type(exc).__name__
    if isinstance(exc, GenerationFailure):
        return exc.reason
    if isinstance(exc, TimeoutError):
        return "timed out waiting for the server"
    return type(exc).__name__


async def _is_ready(gen: MusicGenerator, progress: _VersionProgress) -> bool:
    try:
        progress(coded(Stage.MUSIC_CHECKING_SERVICE), 0, None)
        if await gen.is_available():
            return True
        logger.info(f"{gen.name} unavailable, trying next...")
    except Exception as exc:
        # WHY broad: see _run; a backend's availability probe fails in its own vocabulary.
        logger.warning("Music backend %s failed (%s); trying next backend", gen.name, _why(exc))
    return False


async def _run(
    gen: MusicGenerator, request: GenerationRequest, progress: _VersionProgress
) -> GenerationResult | None:
    """One request on one backend, or None when it fails or makes unusable audio."""
    try:
        logger.info(f"Generating with {gen.name}")
        progress(coded(Stage.MUSIC_GENERATING), 0, None)
        result = await gen.generate(request, progress)
    except Exception as exc:
        # WHY broad: the point of a backend chain is that one backend
        # failing is not the run failing, and each backend fails in its
        # own vocabulary — a hosted one raises httpx.HTTPStatusError,
        # which is neither RuntimeError nor OSError and used to escape
        # the chain entirely. CancelledError is a BaseException and
        # still propagates.
        # No exc_info: a backend's exception text can carry its URL or
        # key, so the log gets the reason from `_why`, never the raw text.
        progress(coded(Stage.MUSIC_NEXT_SERVICE), 0, None)
        logger.warning("Music backend %s failed (%s); trying next backend", gen.name, _why(exc))
        return None
    if reason := validate_generated_audio(result.audio_path):
        logger.warning("Music backend %s rejected: %s; trying next backend", gen.name, reason)
        return None
    return result


def _ace_step_generators(app_config) -> tuple[list[MusicGenerator], str]:
    """The generated-music backends, best rung first, and why none when there are none.

    Flash's rungs when this host holds it and has it installed, then ACE-Step XL where it
    fits (`ace_step_music_path`); a host without Flash gets XL alone. A take that fails on a
    rung falls to the next one, and when the last fails the film plays the bundled library.
    """
    from immich_memories.audio.generators.ace_step_music_path import (
        FLASH_API_ENGINE,
        music_path_for,
    )
    from immich_memories.audio.generators.factory import create_generator

    ace = getattr(app_config, "ace_step", None)
    if not (ace and ace.enabled):
        return [], ""
    path = music_path_for(ace)
    if not path.generate:
        logger.info(f"Pipeline: ACE-Step skipped: {path.reason}")
        return [], path.reason
    if path.engine == FLASH_API_ENGINE:
        logger.info("Pipeline: music ladder: Flash server, then the bundled library")
        return [create_generator("flash_api", ace)], ""
    if path.engine != "flash":
        logger.info(f"Pipeline: ACE-Step enabled (mode={ace.mode})")
        return [create_generator("ace_step", ace)], ""
    generators = [create_generator("flash", ace, plan=plan) for plan in path.rungs]
    logger.info(
        "Pipeline: music ladder: %s%s, then the bundled library",
        ", ".join(g.name for g in generators),
        ", ACE-Step XL" if path.xl_after else "",
    )
    if path.xl_after:
        generators.append(create_generator("ace_step", ace))
    return generators, ""


def _require_generators(generators: list[MusicGenerator], skipped_because: str) -> None:
    if generators:
        return
    if skipped_because:
        raise ValueError(f"ACE-Step will not generate: {skipped_because}")
    raise ValueError(
        "No music generation backends enabled. "
        "Enable at least one of: musicgen.enabled, ace_step.enabled"
    )


def create_pipeline(app_config, *, separate_stems: bool = True) -> MusicPipeline:
    """Create a MusicPipeline from the application config.

    Reads musicgen and ace_step sections from the app config to build
    the generator priority list and stem separator.

    Stem separation priority:
    1. MusicGen API (if enabled) — established, supports 2-stem and 4-stem
    2. Owned inference service (if configured), with optional local fallback
    3. Local Demucs (if demucs package installed) — zero-config fallback

    ``separate_stems=False`` skips the separator for callers that only need a
    full track. CLI and UI generation retain stems for the final mix.
    """
    generators: list[MusicGenerator] = []
    stem_separator: StemSeparator | None = None

    # ACE-Step as primary generator (if enabled)
    ace_step, skipped_because = _ace_step_generators(app_config)
    ace_step_enabled = bool(ace_step)
    generators.extend(ace_step)

    # MusicGen: stem separator always, and generation behind ACE-Step in the chain.
    # It used to be added as a generator only when ACE-Step was off, which left
    # `generators` one element long in every configuration and made the fallback
    # chain unreachable (#499).
    musicgen = _musicgen(app_config)
    if musicgen is not None:
        generators.append(musicgen)
        role = "fallback generation" if ace_step_enabled else "generation"
        logger.info(
            "Pipeline: MusicGen enabled (%s%s)",
            role,
            " + Demucs stems" if separate_stems else "",
        )
    if separate_stems:
        stem_separator = _stem_separator(app_config, musicgen)

    _require_generators(generators, skipped_because)

    return MusicPipeline(
        generators=generators,
        stem_separator=stem_separator,
    )


def _musicgen(app_config) -> MusicGenerator | None:
    from immich_memories.audio.generators.factory import create_generator

    if getattr(app_config, "musicgen", None) and app_config.musicgen.enabled:
        return create_generator("musicgen", app_config.musicgen)
    return None


def _stem_separator(app_config, musicgen: MusicGenerator | None) -> StemSeparator | None:
    if musicgen is not None:
        # MusicGenBackend satisfies StemSeparator (has separate_stems method)
        return musicgen  # type: ignore[return-value]
    inference_url = getattr(getattr(app_config, "inference", None), "facts_base_url", "")
    if isinstance(inference_url, str) and inference_url:
        from immich_memories.audio.generators.inference_demucs import InferenceDemucs

        fallback = _try_local_demucs() if app_config.inference.fallback_to_local else None
        return InferenceDemucs(inference_url, fallback=fallback)
    # Auto-detect local Demucs when no remote separator is configured.
    return _try_local_demucs()


def _try_local_demucs() -> StemSeparator | None:
    """Create a local Demucs backend if the package is installed."""
    from contextlib import suppress

    with suppress(ImportError):
        from immich_memories.audio.generators.demucs_local import (
            DemucsLocalBackend,
            is_demucs_importable,
        )

        if is_demucs_importable():
            logger.info("Pipeline: Local Demucs detected — using for stem separation")
            return DemucsLocalBackend()

    logger.info("Pipeline: No stem separator available (install demucs or enable musicgen)")
    return None
