"""Audio mixing with intelligent ducking and music looping."""

from __future__ import annotations

import contextlib
import json
import logging
import math
import subprocess
import tempfile
from collections.abc import Collection, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from immich_memories.db import Store
    from immich_memories.generate import GenerationParams

from immich_memories.audio.audio_decode import audio_timeout
from immich_memories.audio.film_sound_encode import put_sound_on_film
from immich_memories.audio.clip_sound import (
    HEARS_AHEAD_SECONDS,
    Gap,
    Heard,
    gap_filter,
    loud_moments,
    short_gaps,
    while_heard,
)
from immich_memories.ending_timing import DUCKING_LEAVES_SECONDS, ENDING_SECONDS
from immich_memories.delivery_timestamp import carry_capture_instant
from immich_memories.processing.clip_probing import probe_format_duration
from immich_memories.processing.ffmpeg_runner import audio_file_source
from immich_memories.processing.join_policy import overlap_frames
from immich_memories.security import validate_audio_path, validate_video_path

logger = logging.getLogger(__name__)


def db_to_linear(db: float, min_val: float = 1.0, max_val: float = 64.0) -> float:
    """Convert dB to linear scale for FFmpeg parameters.

    FFmpeg's sidechaincompress 'makeup' parameter expects linear scale (1-64).
    Formula: linear = 10^(dB/20)

    Args:
        db: Value in decibels
        min_val: Minimum allowed linear value
        max_val: Maximum allowed linear value

    Returns:
        Linear value clamped to [min_val, max_val]
    """
    linear = 10 ** (db / 20)
    return max(min_val, min(max_val, linear))


@dataclass
class DuckingConfig:
    """Configuration for audio ducking (lowering music when speech is present)."""

    # Threshold for sidechain compression (0.0-1.0)
    # Lower values = more sensitive to speech
    threshold: float = 0.02

    # Compression ratio (how much to lower music)
    # Higher = more aggressive ducking (4.0 = moderate, smoother than 6.0)
    ratio: float = 4.0

    # Attack time in milliseconds (how fast ducking kicks in)
    # 100ms = smooth fade down, not too abrupt
    attack_ms: float = 100.0

    # Release time in milliseconds (how fast music comes back)
    # 600ms = back at its own level in about 0.6 s, so a photo after a clip has its music.
    # Between words it stays low by itself (clip_sound.SHORT_GAP_SECONDS)
    release_ms: float = 600.0

    # Makeup gain in dB (boost after compression)
    makeup_db: float = 0.0

    # Music volume reduction in dB (base level before ducking)
    music_volume_db: float = -6.0

    # What music_volume_db is when nobody sets it: the film's loudness is set for that one.
    usual_volume_db: float = -6.0

    def at_usual_volume(self) -> DuckingConfig:
        return replace(self, music_volume_db=self.usual_volume_db)


@dataclass
class MixConfig:
    """Configuration for audio mixing."""

    ducking: DuckingConfig
    fade_in_seconds: float = 2.0
    # The length of a film's ending, so the music goes with the picture.
    fade_out_seconds: float = ENDING_SECONDS
    # How long the film's ending lasts; 0 when it has none. The music comes back up from
    # under the last clip's sound there, rather than ending the film ducked.
    ending_seconds: float = 0.0
    music_starts_at: float = 0.0  # Seconds into video
    normalize_audio: bool = True
    # Timeline windows [start, end) of the clips whose own sound is music. While it is heard the
    # soundtrack steps aside (#466): near-mute, not sidechain-lowered.
    mute_windows: list[tuple[float, float]] | None = None
    # The song's beats in the film's seconds, where they are known: it is back on one of them.
    music_beats: tuple[float, ...] = ()
    # Where the film lets a short loud sound stand out above the song.
    lift_windows: Sequence[Gap] = ()


def get_audio_duration(audio_path: Path) -> float:
    """Get the duration of an audio file in seconds.

    Args:
        audio_path: Path to the audio file

    Returns:
        Duration in seconds
    """
    # Validate path before subprocess call
    validated_path = validate_audio_path(audio_path, must_exist=True)
    return probe_format_duration(validated_path)


def get_video_duration(video_path: Path) -> float:
    """Get the duration of a video file in seconds.

    Args:
        video_path: Path to the video file

    Returns:
        Duration in seconds
    """
    # Validate as video, then use audio duration probe (same ffprobe command)
    validated_path = validate_video_path(video_path, must_exist=True)
    # Re-use the audio duration function with validated path
    return probe_format_duration(validated_path)


def plan_loop_copies(*, audio_duration: float, target_duration: float, crossfade: float) -> int:
    """How many copies of a track are needed to cover ``target_duration``.

    Consecutive copies overlap by ``crossfade`` seconds, so each repeat adds
    ``audio_duration - crossfade``, not the full track length.
    """
    if audio_duration >= target_duration:
        return 1
    # A crossfade cannot be longer than the track it joins.
    effective = max(audio_duration - min(crossfade, audio_duration / 2), 0.01)
    return max(2, math.ceil((target_duration - audio_duration) / effective) + 1)


def loop_audio_to_duration(
    audio_path: Path,
    target_duration: float,
    output_path: Path | None = None,
    crossfade_seconds: float = 2.0,
) -> Path:
    """Loop an audio file to reach target duration with crossfade.

    Args:
        audio_path: Path to the source audio
        target_duration: Target duration in seconds
        output_path: Output path (auto-generated if None)
        crossfade_seconds: Crossfade duration between loops

    Returns:
        Path to the looped audio file
    """
    if output_path is None:
        # Use NamedTemporaryFile for secure temp file creation (no race condition)
        tmp = tempfile.NamedTemporaryFile(suffix=".mp3", prefix="looped_", delete=False)
        tmp.close()
        output_path = Path(tmp.name)

    audio_duration = get_audio_duration(audio_path)

    if audio_duration <= 0:
        raise ValueError(f"Could not determine duration of {audio_path}")

    # If audio is already long enough, just trim it
    if audio_duration >= target_duration:
        cmd = [
            "ffmpeg",
            "-y",
            "-i",
            str(audio_path),
            "-t",
            str(target_duration),
            "-acodec",
            "libmp3lame",
            "-q:a",
            "2",
            str(output_path),
        ]
        subprocess.run(cmd, capture_output=True, check=True, timeout=audio_timeout(target_duration))
        return output_path

    copies = plan_loop_copies(
        audio_duration=audio_duration,
        target_duration=target_duration,
        crossfade=crossfade_seconds,
    )
    # A crossfade cannot be longer than half the track it joins on either side.
    fade = min(crossfade_seconds, audio_duration / 2)

    # WHY: acrossfade joins two streams, so the track is opened once per copy and
    # the copies are folded together pairwise. Without this the loop is a butt
    # splice and every repeat clicks. Each copy is read inside the graph, not as
    # an `-i` input, so a short copy cannot end the loop early (#3114).
    source = audio_file_source(audio_path)
    chain = [f"{source}[c{index}]" for index in range(copies)]
    previous = "c0"
    for index in range(1, copies):
        label = f"x{index}"
        chain.append(f"[{previous}][c{index}]acrossfade=d={fade}:c1=tri:c2=tri[{label}]")
        previous = label

    fade_out_start = max(target_duration - 2, 0)
    chain.append(
        f"[{previous}]atrim=0:{target_duration},"
        f"afade=t=in:st=0:d=1,afade=t=out:st={fade_out_start}:d=2[out]"
    )

    cmd = [
        "ffmpeg",
        "-y",
        "-filter_complex",
        ";".join(chain),
        "-map",
        "[out]",
        "-acodec",
        "libmp3lame",
        "-q:a",
        "2",
        str(output_path),
    ]

    try:
        subprocess.run(cmd, capture_output=True, check=True, timeout=audio_timeout(target_duration))
    except subprocess.CalledProcessError as e:
        logger.error(f"Loop failed: {e.stderr.decode() if e.stderr else e}")
        raise

    return output_path


def mix_audio_with_ducking(
    video_path: Path,
    music_path: Path,
    output_path: Path,
    config: MixConfig | None = None,
) -> Path:
    """Mix background music with video, ducking music when speech is present.

    Uses FFmpeg's sidechaincompress filter to automatically lower music
    volume when the video's audio is louder (speech, sound effects, etc.).

    Args:
        video_path: Path to the video file
        music_path: Path to the background music
        output_path: Path for the output video
        config: Mixing configuration

    Returns:
        Path to the output video
    """
    if config is None:
        config = MixConfig(ducking=DuckingConfig())

    ducking = config.ducking
    video_duration = get_video_duration(video_path)

    # First, ensure music is long enough
    music_duration = get_audio_duration(music_path)
    music_to_use = music_path

    if music_duration < video_duration:
        logger.info(f"Looping music from {music_duration:.1f}s to {video_duration:.1f}s")
        # Use NamedTemporaryFile for secure temp file creation (no race condition)
        tmp = tempfile.NamedTemporaryFile(suffix=".mp3", prefix="looped_music_", delete=False)
        tmp.close()
        looped_music = Path(tmp.name)
        music_to_use = loop_audio_to_duration(music_path, video_duration, looped_music)

    # Build the complex filter for ducking
    source_filter = film_sound_filter(config, video_duration)
    gaps = short_gaps(video_path, source_filter, ducking.threshold, video_duration)
    aside = while_heard(config.mute_windows or (), video_path, source_filter, video_duration)

    def graph(at: DuckingConfig) -> str:
        return ";".join(
            _build_ducking_filter(config, at, video_duration, music_to_use, gaps, aside)
        )

    try:
        logger.info("Mixing audio with ducking...")
        put_sound_on_film(
            video_path,
            graph(ducking),
            output_path,
            video_duration,
            at_usual_volume=graph(ducking.at_usual_volume()),
        )
        carry_capture_instant(video_path, output_path)
        logger.info(f"Audio mixed successfully: {output_path}")
    except subprocess.CalledProcessError as e:
        logger.error(f"Audio mixing failed: {e.stderr.decode() if e.stderr else e}")
        raise
    finally:
        # Cleanup looped music if we created it
        if music_to_use != music_path and music_to_use.exists():
            with contextlib.suppress(OSError):
                music_to_use.unlink()

    return output_path


def ducking_key_filter(config: MixConfig, video_duration: float, gaps: Sequence[Gap] = ()) -> str:
    """What the sound that ducks the music goes through.

    It keeps sounding quietly in the short gaps between two sounds, runs a little ahead of the
    film, and leaves as the ending starts.
    """
    ahead = (
        f"atrim=start={HEARS_AHEAD_SECONDS},asetpts=PTS-STARTPTS,apad=whole_dur={video_duration}"
    )
    sound = f"{gap_filter(gaps)},{ahead}"
    if config.ending_seconds <= 0:
        return sound
    start = max(0.0, video_duration - config.ending_seconds)
    return f"{sound},afade=t=out:st={start}:d={DUCKING_LEAVES_SECONDS}"


def film_sound_filter(config: MixConfig, video_duration: float) -> str:
    """The film's own sound as every mix takes it: the picture's length, normalised if asked.

    WHY apad+atrim: some FFmpeg versions decode padded AAC shorter than the container says.
    """
    pad = f"apad=whole_dur={video_duration},atrim=0:{video_duration},"
    if not config.normalize_audio:
        return pad
    # loudnorm hands over large 192 kHz blocks, the film's last 3 s as one. While FFmpeg 6 waits
    # for one, a compressor listening to it loses the music: resampled, and in small blocks.
    return f"{pad}loudnorm=I=-16:TP=-1.5:LRA=11,aresample=48000,asetnsamples=n=1024:p=0,"


def step_back(ducking: DuckingConfig, share: float = 1.0) -> str:
    """The compressor that lowers music while its key sounds; `share` scales the ratio."""
    return (
        f"sidechaincompress=threshold={ducking.threshold}:ratio={ducking.ratio * share}:"
        f"attack={ducking.attack_ms}:release={ducking.release_ms}:"
        f"makeup={db_to_linear(ducking.makeup_db):.2f}"
    )


# How long the music takes to come back after a clip with music of its own, as after any other
# sound of the film. With known beats it ends on the first one that leaves it most of that time.
_RETURN_SECONDS = 0.6
_SHORTEST_RETURN = 0.4
# A clip's sound that fades for this long covers the song's return.
_CROSSFADE_SECONDS = 0.2
# WHY 0.05 not 0: dead silence reads as an error; -26 dB reads as stepping aside.
_ASIDE = 0.05


def song_returns_at(fades: float, gone: float, beats: Sequence[float]) -> float:
    """When the music is back at its own level after a clip's own music fades and is gone.

    One fades into the other. A cut has no fade to hide the return, which then takes its own
    time and lands on a beat.
    """
    if gone - fades >= _CROSSFADE_SECONDS:
        return gone
    on_beat = (at for at in beats if at >= gone + _SHORTEST_RETURN)
    return next(on_beat, gone + _RETURN_SECONDS)


def step_aside_filter(
    aside: Sequence[Heard], beats: Sequence[float], *, level: float = _ASIDE
) -> str:
    """The music out of the way of the clips' own music while that is heard, then evenly back.

    It leaves as that comes in and returns as it fades, by the same number of dB each moment.
    On a cut it leaves at once, and the cut masks it.
    """
    if not aside:
        return ""
    # FFmpeg sets the volume once per block of samples: 10 ms blocks make the rise a slope.
    steps = ",asetnsamples=n=480:p=0"
    for own in aside:
        back = song_returns_at(own.fades, own.gone, beats)
        leaving = f"(t-{own.comes})/{max(own.full - own.comes, 0.01)}"
        returning = f"({back}-t)/{back - own.fades}"
        steps += (
            f",volume=eval=frame:volume='if(between(t,{own.comes},{back}),"
            f"pow({level},min(1,min({leaving},{returning}))),1)'"
        )
    return steps


def lift_filter(windows: Sequence[Gap]) -> str:
    """Lower the song by 6 dB for each burst. Overlapping fades take it down only once."""
    heard: list[Heard] = []
    for start, end in sorted(windows):
        comes = start - HEARS_AHEAD_SECONDS
        if heard and comes <= heard[-1].gone:
            previous = heard.pop()
            comes, start, end = previous.comes, previous.full, max(previous.fades, end)
        heard.append(Heard(comes, start, end, end + _RETURN_SECONDS))
    return step_aside_filter(heard, (), level=0.5)


def _build_ducking_filter(
    config: MixConfig,
    ducking: DuckingConfig,
    video_duration: float,
    music_path: Path,
    gaps: Sequence[Gap] = (),
    aside: Sequence[Heard] = (),
) -> list[str]:
    """Build FFmpeg filter parts for audio ducking.

    The film is input 0; the graph reads the music itself (audio_file_source
    says why: fed as an `-i` input on FFmpeg 7, it stopped partway, #3114).
    """
    filter_parts = []

    # Prepare music: trim to video length, apply volume, add fades
    music_filter = f"{audio_file_source(music_path)},atrim=0:{video_duration}"
    music_filter += f",volume={ducking.music_volume_db}dB"
    music_filter += step_aside_filter(aside, config.music_beats)
    music_filter += lift_filter(config.lift_windows)

    if config.fade_in_seconds > 0:
        music_filter += f",afade=t=in:st={config.music_starts_at}:d={config.fade_in_seconds}"

    if config.fade_out_seconds > 0:
        fade_start = video_duration - config.fade_out_seconds
        music_filter += f",afade=t=out:st={fade_start}:d={config.fade_out_seconds}"

    music_filter += "[music]"
    filter_parts.append(music_filter)

    # Prepare video audio (normalize if requested)
    # WHY: Split into two copies — FFmpeg 6.x doesn't allow consuming a label twice.
    # [key] feeds sidechaincompress (as sidechain input), [vamix] feeds amix.
    filter_parts.extend(
        (
            f"[0:a]{film_sound_filter(config, video_duration)}asplit=2[key][vamix]",
            f"[key]{ducking_key_filter(config, video_duration, gaps)}[va]",
        )
    )

    sidechain_filter = f"[music][va]{step_back(ducking)}[ducked_music]"
    filter_parts.extend(
        (
            sidechain_filter,
            # WHY: duration=longest + final apad/atrim = belt-and-suspenders for
            # correct output duration. amix duration=longest should produce full
            # length, but some FFmpeg versions write incorrect stream duration
            # metadata. The final apad/atrim guarantees both the actual samples
            # AND the metadata match video_duration.
            # WHY normalize=0: amix defaults to scaling inputs down so a 2-input
            # sum cannot clip, which measured 6 dB quieter on equal-level tones
            # (#2070) — the bundled-music path only ran through this function and
            # landed at -29 to -35 dBFS against generated music's -21 to -24,
            # because mix_audio_with_4stem_ducking already sets normalize=0 and
            # leaves the limiter of the finished film to guard the ceiling instead.
            "[vamix][ducked_music]amix=inputs=2:duration=longest:"
            "dropout_transition=2:normalize=0,"
            f"apad=whole_dur={video_duration},atrim=0:{video_duration}",
        )
    )

    return filter_parts


def music_mute_windows(
    clips: list,
    transitions: list[str],
    fade_duration: float,
    *,
    fps: float = 30,
) -> list[tuple[float, float]]:
    """Timeline windows of clips whose own audio is music (#466).

    Count whole clip and overlap frames, just as the assembler does, before
    converting to seconds. Adjacent music windows merge so
    the soundtrack does not pump between back-to-back concert clips.
    """
    windows: list[tuple[int, int]] = []
    fade_frames = int(fade_duration * fps)
    start = 0
    for idx, clip in enumerate(clips):
        if idx > 0 and idx - 1 < len(transitions):
            start -= overlap_frames(transitions[idx - 1], fade_frames)
        end = start + int(clip.duration * fps)
        if getattr(clip, "has_music", False):
            # The last clip's sound runs on under the ending.
            until = end + int(getattr(clip, "sound_tail", 0.0) * fps)
            if windows and start <= windows[-1][1]:
                windows[-1] = (windows[-1][0], until)
            else:
                windows.append((start, until))
        start = end
    return [(start / fps, end / fps) for start, end in windows]


def _banked_windows(params: GenerationParams, sounds: Collection[str], store: Store) -> dict:
    from immich_memories.analysis.clips.bound_sample import source_metadata_digest
    from immich_memories.analysis.clips.clip_facts import facts_producer
    from immich_memories.store.cut_measurements import banked_motion_residuals

    digests = {
        clip.asset.id: source_metadata_digest(clip.asset)
        for clip in params.clips
        if clip.asset.id in sounds
    }
    speech = params.config.speech
    facts = {}
    if speech.enabled:
        producer = facts_producer(json.dumps(speech.model_dump(), sort_keys=True))
        facts = banked_motion_residuals(store, digests, producer)
    # The window pass also banks loudness where the speech detector wasn't installed.
    missing = {key: digest for key, digest in digests.items() if key not in facts}
    if missing:
        facts.update(banked_motion_residuals(store, missing, facts_producer("no-speech")))
    return facts


def music_lift_windows(params: GenerationParams, parts: Sequence[dict], store: Store) -> list[Gap]:
    """Map banked rises onto the finished film, including the trims the renderer made."""
    if not params.original_audio or not params.config.effects.enabled:
        return []
    sounds = {part["key"]: part["sound"] for part in parts if "sound" in part}
    if not sounds:
        return []
    speech = {choice.asset_id: choice.speech for choice in params.editorial_selections}
    windows = []
    for key, row in _banked_windows(params, sounds, store).items():
        source, at, held = sounds[key]
        words = [*speech.get(key, ()), *row.get("speech", ())]
        for start, end in loud_moments(row.get("loudness", ()), words):
            left, right = max(source, start), min(source + held, end)
            if round(right - left, 3) >= 0.5:
                windows.append((at + left - source, at + right - source))
    return sorted(windows)
