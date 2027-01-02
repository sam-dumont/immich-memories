"""Audio extraction, mixing, and muxing for the streaming assembler."""

from __future__ import annotations

import contextlib
import logging
import math
import re
import shutil
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

import numpy as np

from immich_memories.audio.film_sound_encode import (
    FILM_SOUND_BITRATE,
    FILM_SOUND_ENCODER,
    RECORDING_FLOOR,
    encode_within_peak,
    final_mix_safety_filter,
)
from immich_memories.delivery_timestamp import (
    DROP_DEMUXED_TAGS,
    capture_metadata_args,
    stamp_capture_instant,
)
from immich_memories.processing.ffmpeg_runner import (
    audio_file_source,
    ffmpeg_error_excerpt,
    ffmpeg_exit_reason,
    filter_complex_from_file,
)
from immich_memories.processing.join_policy import CUT, DIP, edge_seconds
from immich_memories.processing.split_edits import (
    CUT_RAMP,
    SAMPLE_RATE,
    SPLIT_BLEND,
    ClipSound,
    SoundJoin,
    describe_splits,
    sound_joins,
    sound_reach,
    split_offsets,
)

if TYPE_CHECKING:
    from datetime import datetime

    from immich_memories.processing.assembly_config import AssemblyClip
    from immich_memories.processing.probe_cache import ProbeCache

logger = logging.getLogger(__name__)


AUDIO_FORMAT = "aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo"

# WHY: FFmpeg holds ~75 MB resident per loudnorm instance whatever the clip's
# length, and a left-deep acrossfade chain keeps buffering the prefix it has
# already mixed, so its cost climbs faster than linearly past ~100 links. One
# graph carrying every clip therefore scales with the length of the cut: a
# 174-clip mix measures ~13 GB of loudnorm on top of ~2.4 GB of chain buffers,
# and the NAS that reported #782 had 4 GB, so the kernel killed FFmpeg without
# an error line for the log to quote. Rendering clips one at a time and merging
# in bounded groups takes the clip count out of the memory bill entirely.
_MERGE_GROUP_SIZE = 24
_SEGMENT_TIMEOUT_S = 300
_MERGE_TIMEOUT_S = 900


def _segment_chain(
    clip: AssemblyClip,
    fps: int,
    normalize_audio: bool = True,
    privacy_mode: bool = False,
    dips: tuple[float, float] = (0.0, 0.0),
    window: tuple[int, int] | None = None,
) -> str:
    """Build the filter chain that renders one clip's audio as a segment.

    Uses frame-aligned durations (int(dur * fps) / fps) so audio timing
    matches the video frame count exactly — prevents cumulative drift.
    A `window` (first sample, sample count) plays the sound of a J or L cut
    instead: it starts and ends where the split puts it, not with the picture.
    """
    # WHY: The video consumes int(clip.duration * fps) frames per clip.
    # Audio must match this exact frame-aligned duration, not clip.duration.
    # Without this, int() truncation loses ~0.017s/clip → ~1.2s drift at 70 clips.
    frame_dur = int(clip.duration * fps) / fps
    if getattr(clip, "is_title_screen", False):
        return f"atrim=0:{frame_dur},{AUDIO_FORMAT}"
    if window is not None:
        frame_dur = window[1] / SAMPLE_RATE
    # A dip takes the sound down with the picture, and back up after it; a cut ramps it.
    dip_in, dip_out = dips
    dip_fades = (f",afade=t=in:d={dip_in}" if dip_in else "") + (
        f",afade=t=out:st={frame_dur - dip_out}:d={dip_out}" if dip_out else ""
    )

    # WHY: Single-pass loudnorm can emit NaN samples for short silent inputs
    # (common for generated photo clips). AAC rejects those samples with EINVAL.
    # Replace only non-finite output with digital silence, then undo loudnorm's
    # internal high-rate resampling so every transition receives stable 48 kHz.
    # WHY (#2709): a still's sound is the silence its render generated, which loudnorm
    # hands back unchanged (measured sample for sample), at the cost of a resample to
    # 192 kHz and back.
    loudnorm = (
        ",loudnorm=I=-16:TP=-1.5:LRA=11:print_format=json,"
        f"aeval='if(isnan(val(ch)),0,val(ch))':c=same,{AUDIO_FORMAT},ebur128=framelog=info"
        if normalize_audio and not getattr(clip, "is_photo", False)
        else ""
    )
    # WHY: lowpass=300 on top of segment-wise reversal creates a warm "mumble" —
    # you hear people talking but can't understand words. The reversal destroys
    # phoneme order; the lowpass removes remaining high-freq consonant artifacts.
    privacy_muffle = ",lowpass=f=300" if privacy_mode else ""
    # WHY: the sound is padded to its length before loudnorm, which one-pass loses up to
    # 100 ms of at the end (its last partial block); trimming afterwards cannot put them
    # back, so every normalised clip ended early and the film's sound ran further ahead
    # of its picture at each clip. Its samples are recounted and padded back at the end.
    # Sample-counted trims go after loudnorm only: fed one, loudnorm hands back a quarter.
    count = window[1] if window is not None else round(frame_dur * SAMPLE_RATE)
    seek = _window_seek(window[0]) if window else ""
    return (
        f"{AUDIO_FORMAT},aresample=async=1,asetpts=PTS-STARTPTS,{seek}"
        f"apad=whole_dur={frame_dur},atrim=0:{frame_dur}"
        f"{loudnorm}{privacy_muffle},"
        f"asetpts=N/SR/TB,apad=whole_len={count},atrim=end_sample={count}{dip_fades}"
    )


def _window_seek(first: int) -> str:
    """Start a split's window at sample `first`; below zero, on that much silence."""
    if first < 0:
        return f"adelay=delays={-first}S:all=1,"
    if first > 0:
        return f"atrim=start={first / SAMPLE_RATE:.9f},asetpts=PTS-STARTPTS,"
    return ""


def _dip_seconds(
    transitions: list[str], count: int, fade_seconds: float
) -> list[tuple[float, float]]:
    """Seconds each clip's sound dips in on and out on, from the joins on either side."""
    joins = [CUT, *transitions, CUT]
    return [
        (
            edge_seconds(DIP, fade_seconds) if joins[i] == DIP else 0.0,
            edge_seconds(DIP, fade_seconds) if joins[i + 1] == DIP else 0.0,
        )
        for i in range(count)
    ]


def _edge_fades(
    transitions: list[str], joins: list[SoundJoin], fade_seconds: float
) -> list[tuple[float, float]]:
    """Each clip's sound fades: a dip's, else a short ramp where two sounds butt together.

    Two waveforms spliced sample to sample click; ramping each out and in over a few
    milliseconds is inaudible as a fade and keeps the film's length.
    """
    fades = _dip_seconds(transitions, len(transitions) + 1, fade_seconds)
    ramps = [
        CUT_RAMP if kind != DIP and join.overlap == 0 else 0.0
        for kind, join in zip(transitions, joins, strict=True)
    ]
    ramp_in, ramp_out = [0.0, *ramps], [*ramps, 0.0]
    return [
        (max(dip_in, ramp_in[i]), max(dip_out, ramp_out[i]))
        for i, (dip_in, dip_out) in enumerate(fades)
    ]


# A hit is over before half of this many readings, which come ten times a second.
_A_HIT = 11
_READING = re.compile(r" M:\s*(-?[\d.]+)")


def _raised_by_hits(report: str) -> float:
    """How many decibels a bang or a knock adds to a levelled clip: a laugh lasts longer."""
    heard = np.array([float(said) for said in _READING.findall(report)])
    if len(heard) < _A_HIT:
        return 0.0
    around = np.pad(heard, _A_HIT // 2, mode="edge")
    calm = np.median(np.lib.stride_tricks.sliding_window_view(around, _A_HIT), axis=1)
    return max(0.0, _gated(heard) - _gated(calm))


def _gated(heard: np.ndarray) -> float:
    """The level of these readings as the loudness standard takes it, without the pauses."""
    power = 10 ** (heard / 10)
    return float(10 * np.log10(power[power >= power.mean() / 10].mean()))


def _remaining_gain(report: str) -> float:
    """Finish loudnorm's gain in the float mix, so the limiter catches just the hit (#3537).

    A peak can hold a whole short clip below target. Conversely, loudnorm turns up even
    hiss on a short clip. Below the recording floor, restore the original peak instead.
    """
    fields = {
        key: float(value)
        for key, value in re.findall(r'(?m)^\s*"(\w+)"\s*:\s*"(-?\d+\.\d+|-inf)"', report)
    }
    if fields.get("input_i", math.nan) <= RECORDING_FLOOR:
        gain = fields.get("input_tp", math.nan) - fields.get("output_tp", math.nan)
    else:
        gain = fields.get("target_offset", 0.0) + _raised_by_hits(report)
    return gain if math.isfinite(gain) else 0.0


class _Segment(NamedTuple):
    path: Path
    gain_db: float = 0.0

    def source(self) -> str:
        """Read a clip at its measured level, or a group already mixed at that level."""
        gain = f",volume={self.gain_db:.2f}dB" if self.gain_db else ""
        return f"{audio_file_source(self.path)},{AUDIO_FORMAT}{gain}"


def _build_merge_graph(segments: list[_Segment], joins: list[SoundJoin]) -> str:
    """Build the crossfade/concat chain over already-rendered audio segments.

    The graph reads the segments itself rather than taking them as `-i` inputs:
    see audio_file_source for why a join must not race its inputs (#3114).
    """
    if not joins:
        return f"{segments[0].source()}[aout]"
    filter_parts = [f"{segment.source()}[a{i}]" for i, segment in enumerate(segments)]
    current_label = "a0"
    for i, join in enumerate(joins):
        next_label = f"a{i + 1}"
        out_label = f"mix{i}" if i < len(joins) - 1 else "aout"
        # A zero-sample fade is a cut; FFmpeg's d=0 would use its default overlap.
        if join.overlap > 0:
            filter_parts.append(
                f"[{current_label}][{next_label}]"
                f"acrossfade=ns={join.overlap}:c1={join.curve}:c2={join.curve}[{out_label}]"
            )
        else:
            filter_parts.append(f"[{current_label}][{next_label}]concat=n=2:v=0:a=1[{out_label}]")
        current_label = out_label
    return ";".join(filter_parts)


def _silence(duration: float, fps: int) -> list[str]:
    """FFmpeg input arguments for silence lasting exactly a clip's whole frames."""
    frame_dur = int(duration * fps) / fps
    return ["-f", "lavfi", "-i", f"anullsrc=r=48000:cl=stereo:d={frame_dur}"]


def _carries_sound(
    clip: object, index: int, pre_extracted: list[Path] | None, probe_cache: ProbeCache
) -> bool:
    """Whether a clip has sound to mix.

    A title screen never does, nor a clip whose sound is off. A video can be recorded without an audio track
    (#2945): FFmpeg then has nothing to read, so it plays as silence instead of
    failing the film's audio. A WAV the decode pass already extracted counts as
    sound. When the file can't be probed, it is mixed as before and FFmpeg
    reports what is wrong with it.
    """
    from immich_memories.processing.probe_cache import ProbeError

    if getattr(clip, "is_title_screen", False) or getattr(clip, "sound_off", False):
        return False
    if pre_extracted and index < len(pre_extracted):
        extracted = pre_extracted[index]
        if extracted.name and extracted.is_file():
            return True
    try:
        return probe_cache.get(clip.path).has_audio  # type: ignore[attr-defined]
    except (OSError, ProbeError, ValueError):
        return True


def _clip_sources(
    clips: list,
    fps: int,
    reversed_paths: list[Path],
    pre_extracted_audio: list[Path] | None,
    privacy_mode: bool,
    sound: list[bool] | None = None,
) -> list[list[str]]:
    """Pick the FFmpeg input arguments carrying each clip's best audio source.

    Pre-extracted WAVs (from the video decode pass) have exact frame-level
    timing; reversed paths are privacy-processed; original clip paths are the
    fallback. A clip with no sound (a title screen, or a video recorded without
    an audio track) gets generated silence. `sound` says which clips have it;
    without it only title screens are silent.
    """
    if sound is None:
        sound = [not getattr(clip, "is_title_screen", False) for clip in clips]
    sources: list[list[str]] = []
    rev_idx = 0
    for i, clip in enumerate(clips):
        has_pre = (
            pre_extracted_audio
            and not privacy_mode
            and i < len(pre_extracted_audio)
            and pre_extracted_audio[i].name
            and pre_extracted_audio[i].exists()
        )
        if not sound[i]:
            sources.append(_silence(clip.duration, fps))
        elif has_pre and pre_extracted_audio:
            sources.append(["-i", str(pre_extracted_audio[i])])
        elif reversed_paths:
            sources.append(["-i", str(reversed_paths[rev_idx])])
            rev_idx += 1
        else:
            sources.append(["-i", str(clip.path)])
    return sources


def _render_segments(
    clips: list,
    sources: list[list[str]],
    work_dir: Path,
    fps: int,
    normalize_audio: bool,
    privacy_mode: bool,
    dips: list[tuple[float, float]] | None = None,
    windows: list[tuple[int, int] | None] | None = None,
) -> list[_Segment]:
    """Render each clip's audio to its own frame-aligned WAV.

    One FFmpeg process per clip keeps exactly one loudnorm instance alive at a
    time. The WAVs are float32 at 48 kHz, the sample format the merge graph
    works in, so the round trip through disk changes no samples.
    """
    segments: list[_Segment] = []
    for i, clip in enumerate(clips):
        segment = work_dir / f"segment_{i:05d}.wav"
        cmd = [
            "ffmpeg",
            "-y",
            *sources[i],
            "-vn",
            "-af",
            _segment_chain(
                clip,
                fps,
                normalize_audio,
                privacy_mode,
                dips[i] if dips else (0.0, 0.0),
                windows[i] if windows else None,
            ),
            "-c:a",
            "pcm_f32le",
            str(segment),
        ]
        result = subprocess.run(  # noqa: S603
            cmd, capture_output=True, text=True, timeout=_SEGMENT_TIMEOUT_S
        )
        if result.returncode != 0:
            raise RuntimeError(
                f"Audio mixing failed on clip {i} "
                f"({ffmpeg_exit_reason(result.returncode)}): "
                f"{ffmpeg_error_excerpt(result.stderr)}"
            )
        segments.append(_Segment(segment, _remaining_gain(result.stderr)))
    return segments


def _run_merge(
    segments: list[_Segment],
    joins: list[SoundJoin],
    output_path: Path,
) -> None:
    """Crossfade one bounded group of segments into a single WAV."""
    # WHY: the graph grows by ~250 bytes per clip and Linux caps one argv string
    # at 128 KB, so past ~500 clips exec fails with "Argument list too long"
    # before FFmpeg even starts (#780). A script file has no such cap.
    graph_path = output_path.with_suffix(".filter_complex.txt")
    graph_path.write_text(_build_merge_graph(segments, joins), encoding="utf-8")
    cmd = [
        "ffmpeg",
        "-y",
        *filter_complex_from_file(graph_path),
        "-map",
        "[aout]",
        "-c:a",
        "pcm_f32le",
        str(output_path),
    ]
    try:
        result = subprocess.run(  # noqa: S603
            cmd, capture_output=True, text=True, timeout=_MERGE_TIMEOUT_S
        )
    finally:
        graph_path.unlink(missing_ok=True)
    if result.returncode != 0:
        raise RuntimeError(
            f"Audio mixing failed ({ffmpeg_exit_reason(result.returncode)}): "
            f"{ffmpeg_error_excerpt(result.stderr)}"
        )


def _merge_segments(
    segments: list[_Segment],
    joins: list[SoundJoin],
    output_path: Path,
    work_dir: Path,
    *,
    depth: int = 0,
) -> None:
    """Crossfade segments together, never more than _MERGE_GROUP_SIZE at once.

    A crossfade only ever touches the tail of its left input and the head of its
    right one, so merging groups and then merging those groups on the
    transitions that straddle their boundaries yields the same samples, and the
    same total duration, as one flat chain over every segment.
    """
    if len(segments) <= _MERGE_GROUP_SIZE:
        _run_merge(segments, joins, output_path)
        return

    groups: list[_Segment] = []
    boundaries: list[SoundJoin] = []
    for start in range(0, len(segments), _MERGE_GROUP_SIZE):
        chunk = segments[start : start + _MERGE_GROUP_SIZE]
        end = start + len(chunk)
        if len(chunk) == 1:
            groups.append(chunk[0])
        else:
            group_out = work_dir / f"group_{depth}_{start:05d}.wav"
            _run_merge(chunk, joins[start : end - 1], group_out)
            for consumed in chunk:
                consumed.path.unlink(missing_ok=True)
            groups.append(_Segment(group_out))
        if end - 1 < len(joins):
            boundaries.append(joins[end - 1])

    _merge_segments(groups, boundaries, output_path, work_dir, depth=depth + 1)


def _probe_max_audio_bitrate(clips: list, *, probe_cache: ProbeCache | None = None) -> str:
    """Probe clips for highest audio bitrate, never under what a film's sound needs."""
    max_bitrate = 0
    for clip in clips:
        if probe_cache is not None:
            from immich_memories.processing.probe_cache import ProbeError

            with contextlib.suppress(OSError, ProbeError, ValueError):
                max_bitrate = max(max_bitrate, probe_cache.get(clip.path).audio_bitrate)
            continue
        try:
            result = subprocess.run(  # noqa: S603, S607
                [
                    "ffprobe",
                    "-v",
                    "quiet",
                    "-select_streams",
                    "a:0",
                    "-show_entries",
                    "stream=bit_rate",
                    "-of",
                    "csv=p=0",
                    str(clip.path),
                ],
                capture_output=True,
                text=True,
                timeout=10,
            )
            if result.returncode == 0 and result.stdout.strip():
                bitrate = int(result.stdout.strip())
                max_bitrate = max(max_bitrate, bitrate)
        except (ValueError, subprocess.TimeoutExpired):
            continue

    return FILM_SOUND_BITRATE if max_bitrate // 1000 <= 256 else "320k"


class _Margins(NamedTuple):
    """A clip's margin sound, and where in it the picture's sound starts (may be < 0)."""

    path: Path
    start: float


def _clip_sounds(
    clips: list, fps: int, sound: list[bool], pre_extracted: list[Path] | None
) -> list[tuple[ClipSound, _Margins | None]]:
    """What a J or L cut reads about each clip's sound, and the file holding its margins.

    Only a video that kept its margin sound takes part; its own sound must not be
    music, which the soundtrack already steps aside for. Where its picture's sound sits
    in the margins is measured only for a clip with speech, the one a split extends.
    """
    from immich_memories.processing.margin_sound import locate_picture_sound

    result: list[tuple[ClipSound, _Margins | None]] = []
    for index, clip in enumerate(clips):
        length = int(clip.duration * fps) / fps
        margins = getattr(clip, "sound_margins", None)
        heard = getattr(clip, "speech", ())
        if not sound[index] or margins is None or getattr(clip, "has_music", False):
            result.append((ClipSound(length), None))
            continue
        if not heard:
            # No words to keep whole: it may give way, and has nothing to lead or trail with.
            result.append((ClipSound(length, splits=True), None))
            continue
        played = _played_source(clip, index, pre_extracted)
        located = locate_picture_sound(Path(margins), played, length)
        if located is None:
            # Its words cannot be placed on the picture, so no split may come near them.
            logger.info("Clip %d: its sound could not be placed in its margins", index + 1)
            result.append((ClipSound(length), None))
            continue
        before, after = located
        # The speech is on the margin sound's clock; the picture starts `before` into it.
        speech = tuple((start - before, end - before) for start, end in heard)
        own = ClipSound(length, max(before, 0.0), after, speech, splits=True)
        result.append((own, _Margins(Path(margins), before)))
    return result


def _played_source(clip: object, index: int, pre_extracted: list[Path] | None) -> list[str]:
    """FFmpeg input arguments for a clip's sound exactly as its picture plays it."""
    extracted = pre_extracted[index] if pre_extracted and index < len(pre_extracted) else None
    if extracted is not None and extracted.name and extracted.is_file():
        return ["-i", str(extracted)]
    seek = getattr(clip, "input_seek", 0.0)
    return [*(["-ss", f"{seek:.6f}"] if seek else []), "-i", str(clip.path)]  # type: ignore[attr-defined]


def _split_windows(
    clips: list,
    sounds: list[tuple[ClipSound, _Margins | None]],
    reach: list[tuple[int, int]],
    sources: list[list[str]],
    fps: int,
    *,
    privacy_mode: bool,
    work_dir: Path,
) -> list[tuple[int, int] | None]:
    """The sample window each clip's sound plays, where a split moves it; None elsewhere.

    A clip whose sound reaches past its picture plays from its margin sound (muffled
    the same way in privacy mode): its entry in `sources` is pointed there. One that
    only gives way trims its own.
    """
    windows: list[tuple[int, int] | None] = []
    for index, ((_sound, margins), (head, tail)) in enumerate(zip(sounds, reach, strict=True)):
        if head == tail == 0:
            windows.append(None)
            continue
        frames = round(int(clips[index].duration * fps) / fps * SAMPLE_RATE)
        if margins is not None and (head > 0 or tail > 0):
            sources[index] = _margin_source(margins.path, index, privacy_mode, work_dir)
            # Below zero, the window opens on priming the margin sound lacks: silence.
            first = round(margins.start * SAMPLE_RATE) - head
        else:
            first = max(0, -head)
        windows.append((first, frames + head + tail))
    return windows


def _under_the_ending(last: object, offset: float) -> float:
    """The last join's split: the last clip's sound runs on under the ending that took its end."""
    tail_seconds = getattr(last, "sound_tail", 0.0)
    return tail_seconds - SPLIT_BLEND / 2 if tail_seconds else offset


def _margin_source(margins: Path, index: int, privacy_mode: bool, work_dir: Path) -> list[str]:
    if not privacy_mode:
        return ["-i", str(margins)]
    from immich_memories.processing.privacy_audio import apply_privacy_audio

    muffled = work_dir / f"margins_{index:05d}.wav"
    apply_privacy_audio(margins, muffled)
    return ["-i", str(muffled)]


def _encode_film_sound(
    source: list[str],
    output_path: Path,
    seconds: float,
    bitrate: str,
    *,
    fit: float | None = None,
) -> None:
    """Encode the finished sound of a film, which may be published as it is, without music."""
    # WHY: the sound is fitted to the video here, before the AAC encode, so it comes out at
    # the exact right length. Re-encoding it in the mux step would add ~200 ms of priming
    # delay that varies by hardware encoder.
    fitted = f",apad=whole_dur={fit},atrim=0:{fit}" if fit else ""

    def render(dip: str) -> None:
        sound = f"{final_mix_safety_filter()}{fitted}{dip}"
        result = subprocess.run(  # noqa: S603
            ["ffmpeg", "-y", *source, "-vn", "-af", sound]
            + [*FILM_SOUND_ENCODER, "-b:a", bitrate, str(output_path)],
            capture_output=True,
            text=True,
            timeout=_MERGE_TIMEOUT_S,
        )
        if result.returncode != 0:
            raise RuntimeError(
                f"Audio encoding failed ({ffmpeg_exit_reason(result.returncode)}): "
                f"{ffmpeg_error_excerpt(result.stderr)}"
            )

    encode_within_peak(render, output_path, seconds)


def extract_and_mix_audio(
    clips: list,
    transitions: list[str],
    output_path: Path,
    fade_duration: float = 0.5,
    fps: int = 30,
    normalize_audio: bool = True,
    privacy_mode: bool = False,
    pre_extracted_audio: list[Path] | None = None,
    video_duration: float | None = None,
    probe_cache: ProbeCache | None = None,
    *,
    fade_frames: int | None = None,
) -> None:
    """Extract audio from clips and mix with crossfade transitions.

    Renders each clip's audio to its own WAV, then crossfades those segments
    together in bounded groups, so peak memory does not grow with the clip
    count (#782). Output bitrate matches the highest source bitrate.
    The assembler supplies fade_frames; standalone calls quantize fade_duration themselves.
    Applies loudnorm and privacy muffle matching the old filter graph pipeline.

    When privacy_mode is on, audio is pre-processed with segment-wise waveform
    reversal (makes speech unintelligible) before the FFmpeg lowpass mumble filter.

    When pre_extracted_audio is provided, uses those WAV files instead of
    reading audio from the original clip files — avoids a redundant decode pass
    and guarantees audio/video timing alignment.
    """
    if fade_frames is None:
        fade_frames = int(fade_duration * fps)
    audio_bitrate = _probe_max_audio_bitrate(clips, probe_cache=probe_cache)
    logger.info(f"Audio output bitrate: {audio_bitrate} (matched to source max)")

    # WHY: Segment-wise reversal reverses audio in 200ms chunks, destroying
    # phoneme order and making speech unintelligible while preserving rhythm.
    # The reversed audio is saved to temp WAVs that replace clip inputs.
    from immich_memories.processing.probe_cache import ProbeCache

    cache = probe_cache if probe_cache is not None else ProbeCache()
    sound = [
        _carries_sound(clip, index, pre_extracted_audio, cache) for index, clip in enumerate(clips)
    ]
    reversed_paths: list[Path] = []
    if privacy_mode:
        reversed_paths = _preprocess_privacy_audio(
            clips, output_path.parent, pre_extracted_audio, sound
        )

    if len(clips) == 1:
        audio_input = (
            ["-i", _resolve_single_clip_audio(clips[0], reversed_paths, pre_extracted_audio)]
            if sound[0]
            else _silence(clips[0].duration, fps)
        )
        try:
            _encode_film_sound(audio_input, output_path, clips[0].duration, audio_bitrate)
        finally:
            _cleanup_temp_files(reversed_paths)
        return

    sources = _clip_sources(clips, fps, reversed_paths, pre_extracted_audio, privacy_mode, sound)

    work_dir = output_path.parent / f".audio_segments_{output_path.stem}"
    work_dir.mkdir(parents=True, exist_ok=True)
    fade_seconds = fade_frames / fps
    try:
        sounds = _clip_sounds(clips, fps, sound, pre_extracted_audio)
        offsets = split_offsets([s for s, _ in sounds], transitions, fade_seconds)
        offsets[-1] = _under_the_ending(clips[-2], offsets[-1])
        if any(offsets):
            lengths = [s.length for s, _ in sounds]
            logger.info(
                "Sound at the joins: %s",
                describe_splits(offsets, lengths, transitions, fade_seconds),
            )
        joins = sound_joins(transitions, offsets, fade_seconds)
        reach = sound_reach(transitions, offsets, fade_seconds, len(clips))
        windows = _split_windows(
            clips, sounds, reach, sources, fps, privacy_mode=privacy_mode, work_dir=work_dir
        )
        fades = _edge_fades(transitions, joins, fade_seconds)
        # The sound under the ending fades out there, over its second half.
        fades[-2] = (fades[-2][0], max(fades[-2][1], getattr(clips[-2], "sound_tail", 0.0) / 2))
        segments = _render_segments(
            clips, sources, work_dir, fps, normalize_audio, privacy_mode, fades, windows
        )
        finished = work_dir / "film.wav"
        _merge_segments(segments, joins, finished, work_dir)
        length = video_duration or sum(clip.duration for clip in clips)
        _encode_film_sound(
            ["-i", str(finished)], output_path, length, audio_bitrate, fit=video_duration
        )
    finally:
        _cleanup_temp_files(reversed_paths)
        shutil.rmtree(work_dir, ignore_errors=True)


def _resolve_single_clip_audio(
    clip: object, reversed_paths: list[Path], pre_extracted: list[Path] | None
) -> str:
    """Pick the audio source path for a single-clip assembly."""
    is_title = getattr(clip, "is_title_screen", False)
    if reversed_paths:
        return str(reversed_paths[0])
    if pre_extracted and not is_title and pre_extracted[0].name:
        return str(pre_extracted[0])
    return str(getattr(clip, "path", ""))


def _preprocess_privacy_audio(
    clips: list,
    work_dir: Path,
    pre_extracted: list[Path] | None = None,
    sound: list[bool] | None = None,
) -> list[Path]:
    """Pre-process the audio of every clip with sound with segment-wise reversal.

    Returns list of WAV paths (one per clip with sound) in clip order. Without
    `sound`, only title screens are skipped.
    """
    from immich_memories.processing.privacy_audio import apply_privacy_audio

    if sound is None:
        sound = [not getattr(clip, "is_title_screen", False) for clip in clips]
    paths: list[Path] = []
    for i, clip in enumerate(clips):
        if not sound[i]:
            continue
        out = work_dir / f".privacy_audio_{i}.wav"
        source = (
            pre_extracted[i]
            if pre_extracted and i < len(pre_extracted) and pre_extracted[i].is_file()
            else clip.path
        )
        apply_privacy_audio(source, out)
        paths.append(out)
    return paths


def _cleanup_temp_files(paths: list[Path]) -> None:
    for p in paths:
        p.unlink(missing_ok=True)


def probe_duration(path: Path, *, probe_cache: ProbeCache | None = None) -> float:
    """Get actual duration of a media file via ffprobe."""
    if probe_cache is not None:
        from immich_memories.processing.probe_cache import ProbeError

        try:
            return probe_cache.get(path).duration_seconds
        except (OSError, ProbeError, ValueError):
            return 0.0
    from immich_memories.processing.clip_probing import probe_format_duration

    return probe_format_duration(path)


def mux_video_audio(
    video_path: Path,
    audio_path: Path,
    output_path: Path,
    captured_at: datetime | None = None,
) -> None:
    """Mux video and audio streams into final output.

    Uses -c:a copy to avoid double AAC encoding. Re-encoding audio in the
    mux step adds ~200ms of priming sample drift (encoder-dependent), which
    would require a hardware-specific offset to compensate. Stream copy
    preserves the exact timing from the filter graph.

    ``captured_at`` stamps the container with when the memory happened, so a
    server reading the file's own metadata agrees with the upload fields.
    """
    cmd = [
        "ffmpeg",
        "-y",
        "-i",
        str(video_path),
        "-i",
        str(audio_path),
        "-c:v",
        "copy",
        "-c:a",
        "copy",
        *DROP_DEMUXED_TAGS,
        *capture_metadata_args(captured_at),
        "-movflags",
        "+faststart+use_metadata_tags",
        str(output_path),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=3600)  # noqa: S603, S607
    if result.returncode != 0:
        raise RuntimeError(
            f"Muxing failed ({ffmpeg_exit_reason(result.returncode)}): "
            f"{ffmpeg_error_excerpt(result.stderr)}"
        )
    stamp_capture_instant(output_path, captured_at)
