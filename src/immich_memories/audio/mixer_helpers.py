"""Stem-based audio ducking helpers for the audio mixer.

Contains mix_audio_with_stem_ducking and mix_audio_with_4stem_ducking
which provide granular control over individual music stems during speech.
"""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path
from subprocess import SubprocessError

from immich_memories.audio.clip_sound import short_gaps, while_heard
from immich_memories.audio.film_sound_encode import put_sound_on_film
from immich_memories.audio.mixer import (
    DuckingConfig,
    MixConfig,
    db_to_linear,
    ducking_key_filter,
    film_sound_filter,
    get_audio_duration,
    get_video_duration,
    lift_filter,
    loop_audio_to_duration,
    step_aside_filter,
    step_back,
)
from immich_memories.delivery_timestamp import carry_capture_instant
from immich_memories.processing.ffmpeg_runner import audio_file_source

logger = logging.getLogger(__name__)


def stems_covering(stems: list[Path], video_duration: float) -> list[Path]:
    """Loop any stem shorter than the video.

    Without this the stems were trimmed to the video length and simply ran out:
    the music stopped partway and the rest of the video played silent.
    """
    covered: list[Path] = []
    for stem in stems:
        try:
            duration = get_audio_duration(stem)
        except (OSError, ValueError, SubprocessError):
            covered.append(stem)
            continue
        if duration >= video_duration:
            covered.append(stem)
            continue
        looped = stem.parent / f"{stem.stem}_looped.mp3"
        covered.append(loop_audio_to_duration(stem, video_duration, looped))
    return covered


def _cut_to(video_duration: float) -> str:
    """The finished mix at the film's own length.

    WHY the mix runs to its longest input and is cut here: the compressor listens a little ahead,
    so the last of the music comes out after the film's own sound has ended. A mix that ended
    with that sound lost 0.3 s of the song on FFmpeg 6.
    """
    return f"apad=whole_dur={video_duration},atrim=0:{video_duration}"


def mix_audio_with_stem_ducking(
    video_path: Path,
    vocals_path: Path,
    accompaniment_path: Path,
    output_path: Path,
    config: MixConfig | None = None,
    duck_vocals_db: float = -12.0,
) -> Path:
    """Mix background music using separated stems for intelligent ducking.

    This approach uses pre-separated stems (from Demucs) to duck only the
    melodic content while keeping drums/bass at full volume during speech.

    Args:
        video_path: Path to the video file
        vocals_path: Path to the vocals/melody stem
        accompaniment_path: Path to the drums+bass+other stem
        output_path: Path for the output video
        config: Mixing configuration
        duck_vocals_db: How much to lower vocals during speech (dB)

    Returns:
        Path to the output video
    """
    if config is None:
        config = MixConfig(ducking=DuckingConfig())

    ducking = config.ducking
    video_duration = get_video_duration(video_path)
    vocals_path, accompaniment_path = stems_covering(
        [vocals_path, accompaniment_path], video_duration
    )

    def graph(ducking: DuckingConfig) -> str:
        filter_parts = []

        # Prepare accompaniment (drums/bass) - always at full volume
        accompaniment_filter = f"{audio_file_source(accompaniment_path)},atrim=0:{video_duration}"
        accompaniment_filter += f",volume={ducking.music_volume_db}dB"

        if config.fade_in_seconds > 0:
            accompaniment_filter += (
                f",afade=t=in:st={config.music_starts_at}:d={config.fade_in_seconds}"
            )
        if config.fade_out_seconds > 0:
            fade_start = video_duration - config.fade_out_seconds
            accompaniment_filter += f",afade=t=out:st={fade_start}:d={config.fade_out_seconds}"

        accompaniment_filter += "[accompaniment]"
        filter_parts.append(accompaniment_filter)

        # Prepare vocals/melody stem - will be ducked during speech
        vocals_filter = f"{audio_file_source(vocals_path)},atrim=0:{video_duration}"
        vocals_filter += f",volume={ducking.music_volume_db}dB"

        if config.fade_in_seconds > 0:
            vocals_filter += f",afade=t=in:st={config.music_starts_at}:d={config.fade_in_seconds}"
        if config.fade_out_seconds > 0:
            fade_start = video_duration - config.fade_out_seconds
            vocals_filter += f",afade=t=out:st={fade_start}:d={config.fade_out_seconds}"

        vocals_filter += "[vocals_prepared]"
        filter_parts.append(vocals_filter)

        # WHY asplit: the clip audio feeds both the sidechain key and the mix; FFmpeg 6/7
        # refuse a filter label consumed twice (FFmpeg 8 tolerates it, which hid this).
        filter_parts.extend(
            (
                f"[0:a]{film_sound_filter(config, video_duration)}asplit=2[vidaud][key]",
                f"[key]{ducking_key_filter(config, video_duration)}[vidkey]",
            )
        )

        # Apply sidechain compression ONLY to vocals/melody
        # When there's speech, vocals get ducked while accompaniment stays full
        sidechain_filter = (
            f"[vocals_prepared][vidkey]sidechaincompress="
            f"threshold={ducking.threshold}:"
            f"ratio={ducking.ratio}:"
            f"attack={ducking.attack_ms}:"
            f"release={ducking.release_ms}:"
            f"makeup={db_to_linear(duck_vocals_db):.2f}"
            f"[ducked_vocals]"
        )
        filter_parts.extend(
            (
                sidechain_filter,
                "[vidaud][accompaniment][ducked_vocals]"
                f"amix=inputs=3:duration=longest:dropout_transition=2,"
                f"{_cut_to(video_duration)}",
            )
        )

        return ";".join(filter_parts)

    try:
        logger.info("Mixing audio with stem-based ducking...")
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
        logger.error(f"Stem mixing failed: {e.stderr.decode() if e.stderr else e}")
        raise

    return output_path


def mix_audio_with_4stem_ducking(
    video_path: Path,
    drums_path: Path,
    bass_path: Path,
    vocals_path: Path,
    other_path: Path,
    output_path: Path,
    config: MixConfig | None = None,
) -> Path:
    """Mix background music using 4 separated stems for granular ducking.

    Every stem steps back while a clip sounds, the melody most, drums and bass least.

    Args:
        video_path: Path to the video file
        drums_path: Path to the drums stem
        bass_path: Path to the bass stem
        vocals_path: Path to the vocals/melody stem
        other_path: Path to the other instruments stem
        output_path: Path for the output video
        config: Mixing configuration

    Returns:
        Path to the output video
    """
    if config is None:
        config = MixConfig(ducking=DuckingConfig())

    ducking = config.ducking
    video_duration = get_video_duration(video_path)
    drums_path, bass_path, vocals_path, other_path = stems_covering(
        [drums_path, bass_path, vocals_path, other_path], video_duration
    )

    source_filter = film_sound_filter(config, video_duration)
    gaps = short_gaps(video_path, source_filter, ducking.threshold, video_duration)
    aside = while_heard(config.mute_windows or (), video_path, source_filter, video_duration)

    def graph(ducking: DuckingConfig) -> str:
        filter_parts: list[str] = []

        # Input 0 is the film; the graph reads each stem itself (#3114, audio_file_source).

        # Prepare each stem with base volume and fades
        def prepare_stem(stem: Path, name: str) -> str:
            stem_filter = f"{audio_file_source(stem)},atrim=0:{video_duration}"
            stem_filter += f",volume={ducking.music_volume_db}dB"
            stem_filter += step_aside_filter(aside, config.music_beats)
            stem_filter += lift_filter(config.lift_windows)
            if config.fade_in_seconds > 0:
                stem_filter += f",afade=t=in:st={config.music_starts_at}:d={config.fade_in_seconds}"
            if config.fade_out_seconds > 0:
                fade_start = video_duration - config.fade_out_seconds
                stem_filter += f",afade=t=out:st={fade_start}:d={config.fade_out_seconds}"
            stem_filter += f"[{name}_prepared]"
            return stem_filter

        filter_parts.extend(
            (
                prepare_stem(drums_path, "drums"),
                prepare_stem(bass_path, "bass"),
                prepare_stem(vocals_path, "vocals"),
                prepare_stem(other_path, "other"),
            )
        )

        # Prepare video audio
        # Each compressor needs its own sidechain; retain one copy of the source
        # for the final mix, padded to the same clock as the picture.
        filter_parts.extend(
            (
                f"[0:a]{source_filter}asplit=2[key][original]",
                f"[key]{ducking_key_filter(config, video_duration, gaps)},"
                "asplit=4[voice_drums][voice_bass][voice_vocals][voice_other]",
            )
        )

        # Every stem steps back under the clips' sound: the melody most, drums and bass least. The
        # music plays at its own level otherwise, so a stem that stayed up would cover the speech.
        filter_parts.extend(
            f"[{stem}_prepared][voice_{stem}]{step_back(ducking, share)}[ducked_{stem}]"
            for stem, share in (("drums", 0.7), ("bass", 0.7), ("vocals", 1.0), ("other", 0.8))
        )
        # Mix all 5 audio streams: video + 4 stems.
        filter_parts.extend(
            (
                # Averaging five inputs divided the original speech by five.
                "[original][ducked_drums][ducked_bass][ducked_vocals][ducked_other]"
                f"amix=inputs=5:duration=longest:normalize=0,"
                f"{_cut_to(video_duration)}",
            )
        )

        return ";".join(filter_parts)

    try:
        logger.info(
            "Mixing music at %.1f dB in four stems; they step back under the clips' sound",
            ducking.music_volume_db,
        )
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
        logger.error(f"4-stem mixing failed: {e.stderr.decode() if e.stderr else e}")
        raise

    return output_path
