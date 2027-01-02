"""Run-scoped, normalized source-media probing."""

from __future__ import annotations

import hashlib
import json
import math
import re
import subprocess
from dataclasses import dataclass
from fractions import Fraction
from operator import itemgetter
from pathlib import Path
from types import MappingProxyType
from typing import Any

from immich_memories.security import validate_video_path


class ProbeError(RuntimeError):
    """A source file could not be inspected by ffprobe."""


PRESENTATION_POLICY = "complete-visible-video-presentation-v1"


class PresentationIntegrityError(ProbeError):
    """Positive media evidence, distinct from unavailable tools/files or timeouts."""

    def __init__(self, reason: str, evidence: dict) -> None:
        super().__init__(f"Source video integrity failed: {reason}")
        self.reason = reason
        self.evidence = MappingProxyType(evidence | {"reason": reason})


@dataclass(frozen=True, slots=True)
class ProbeKey:
    """Filesystem identity used for one run's source-probe entries."""

    path: Path
    size: int
    mtime_ns: int


@dataclass(frozen=True, slots=True)
class VideoProbe:
    """Normalized metadata from one comprehensive ffprobe invocation."""

    duration_seconds: float
    video_duration_seconds: float
    width: int
    height: int
    fps: float
    codec: str
    bitrate: int
    size_bytes: int
    color_transfer: str | None
    color_primaries: str | None
    bit_depth: int | None
    rotation: int
    video_stream_index: int
    has_video: bool
    has_audio: bool
    audio_codec: str | None
    audio_bitrate: int
    video_start_seconds: float = 0.0
    average_frame_rate: str | None = None
    nominal_frame_rate: str | None = None
    video_time_base: str | None = None
    container_start_seconds: float = 0.0
    container_format: str | None = None
    audio_sample_rate: int = 0
    # The software decoder's output format, e.g. yuv420p10le.
    pixel_format: str | None = None
    # The clockwise turn FFmpeg's autorotate gives the picture (0, 90, 180 or 270).
    # `rotation` drops the direction; a decoder that rotates frames itself needs it.
    display_turn: int = 0
    # Whether the container crops the coded frame (iPhone clips show 1308x1744 out of
    # 1440x1920). `width` and `height` are the shown size, which is what a decode into
    # system memory gives; one that leaves frames in GPU memory does not crop them.
    container_crop: bool = False

    @property
    def resolution(self) -> tuple[int, int] | None:
        """Return display resolution after rotation metadata is applied."""
        if self.width <= 0 or self.height <= 0:
            return None
        if self.rotation in (90, 270):
            return self.height, self.width
        return self.width, self.height

    @property
    def hdr_type(self) -> str | None:
        """Return ``hlg``/``pq`` only for wide-gamut HDR sources."""
        if self.color_primaries != "bt2020":
            return None
        if self.color_transfer == "arib-std-b67":
            return "hlg"
        if self.color_transfer in {"smpte2084", "bt2020-10", "bt2020-12"}:
            return "pq"
        return None


def _number(value: object, default: float = 0.0) -> float:
    try:
        return float(str(value)) if value not in {None, "", "N/A"} else default
    except (TypeError, ValueError):
        return default


def _integer(value: object, default: int = 0) -> int:
    try:
        return int(str(value)) if value not in {None, "", "N/A"} else default
    except (TypeError, ValueError):
        return default


def _parsed_rate(value: str) -> float:
    if "/" in value:
        numerator, denominator = value.split("/", maxsplit=1)
        return float(numerator) / float(denominator) if float(denominator) else 0.0
    return float(value) if value else 0.0


def _frame_rate(stream: dict[str, Any]) -> float:
    for raw_value in (stream.get("avg_frame_rate"), stream.get("r_frame_rate")):
        value = str(raw_value or "")
        try:
            rate = _parsed_rate(value)
        except (TypeError, ValueError, ZeroDivisionError):
            continue
        if math.isfinite(rate) and rate > 0:
            return rate
    return 0.0


def _rotation(stream: dict[str, Any]) -> int:
    for side_data in stream.get("side_data_list", []):
        if "rotation" in side_data:
            return abs(_integer(side_data["rotation"])) % 360
    return 0


def _display_turn(stream: dict[str, Any]) -> int:
    for side_data in stream.get("side_data_list", []):
        if "rotation" in side_data:
            # ffprobe reports the display matrix's counter-clockwise angle.
            return round(-_number(side_data["rotation"]) / 90) * 90 % 360
    return 0


def _shown_size(stream: dict[str, Any]) -> tuple[int, int, bool]:
    """The stream's size once its container crop is applied, and whether it has one.

    FFmpeg before 7.1 neither reports the crop nor applies it, so size and frames agree
    there too: both are the whole coded frame.
    """
    width, height = _integer(stream.get("width")), _integer(stream.get("height"))
    for side_data in stream.get("side_data_list", []):
        across, down = (
            sum(_integer(side_data.get(f"crop_{side}")) for side in sides)
            for sides in (("left", "right"), ("top", "bottom"))
        )
        if (across or down) and width > across and height > down:
            return width - across, height - down, True
    return width, height, False


def _bit_depth(video: dict[str, Any]) -> int | None:
    """FFprobe leaves the field for it empty for HEVC, which is what phones record."""
    said = _integer(video.get("bits_per_raw_sample"), 0)
    if said > 0:
        return said
    pixel_format = str(video.get("pix_fmt") or "")
    deep = re.search(r"(10|12|14|16)(?:le|be)$", pixel_format)
    return int(deep.group(1)) if deep else 8 if pixel_format else None


def _parse_video_probe(data: dict[str, Any]) -> VideoProbe:
    streams = data.get("streams", [])
    video_streams = [stream for stream in streams if stream.get("codec_type") == "video"]
    audio_streams = [stream for stream in streams if stream.get("codec_type") == "audio"]
    video: dict[str, Any] = max(
        video_streams,
        key=lambda stream: _integer(stream.get("width")) * _integer(stream.get("height")),
        default={},
    )
    audio = audio_streams[0] if audio_streams else {}
    format_data = data.get("format", {})
    width, height, container_crop = _shown_size(video)
    return VideoProbe(
        duration_seconds=_number(format_data.get("duration")),
        video_duration_seconds=_number(video.get("duration")),
        width=width,
        height=height,
        container_crop=container_crop,
        fps=_frame_rate(video),
        codec=str(video.get("codec_name") or ""),
        bitrate=_integer(format_data.get("bit_rate")),
        size_bytes=_integer(format_data.get("size")),
        color_transfer=video.get("color_transfer"),
        color_primaries=video.get("color_primaries"),
        bit_depth=_bit_depth(video),
        rotation=_rotation(video),
        display_turn=_display_turn(video),
        video_stream_index=_integer(video.get("index")),
        has_video=bool(video_streams),
        has_audio=bool(audio_streams),
        audio_codec=str(audio.get("codec_name")) if audio.get("codec_name") else None,
        audio_bitrate=_integer(audio.get("bit_rate")),
        audio_sample_rate=_integer(audio.get("sample_rate")),
        video_start_seconds=_number(video.get("start_time")),
        average_frame_rate=video.get("avg_frame_rate"),
        nominal_frame_rate=video.get("r_frame_rate"),
        video_time_base=video.get("time_base"),
        container_start_seconds=_number(format_data.get("start_time")),
        container_format=format_data.get("format_name"),
        pixel_format=video.get("pix_fmt"),
    )


def _microseconds(seconds: float) -> int:
    """Parse a trim option the way av_parse_time does: six fractional digits, truncated."""
    whole, _, fraction = f"{abs(seconds):.9f}".partition(".")
    magnitude = int(whole) * 1_000_000 + int(fraction[:6])
    return -magnitude if seconds < 0 else magnitude


def trim_ticks(seconds: float, clock: Fraction) -> int:
    """Rescale microseconds onto the packet clock, rounding half away like av_rescale_q."""
    return math.floor(Fraction(_microseconds(seconds), 1_000_000) / clock + Fraction(1, 2))


class ProbeCache:
    """Cache comprehensive ffprobe results for the lifetime of one caller-owned run."""

    def __init__(self) -> None:
        self._entries: dict[Path, tuple[ProbeKey, VideoProbe]] = {}
        self._packet_entries: dict[Path, tuple[ProbeKey, dict]] = {}
        self._decoder_identity: str | None = None

    def decoder_identity(self) -> str:
        """Exact decoder version for a persisted byte-bound presentation verdict."""
        if self._decoder_identity is None:
            result = subprocess.run(
                ["ffprobe", "-version"], capture_output=True, text=True, timeout=10, check=False
            )
            if result.returncode or not result.stdout.strip():
                raise ProbeError("FFprobe decoder identity is unavailable")
            self._decoder_identity = result.stdout.splitlines()[0].strip()
        return self._decoder_identity

    def _presentation_identity(
        self, source: Path | str, probe: VideoProbe, proof: dict, key: ProbeKey
    ) -> dict:
        path = Path(source)
        self._assert_source_key(path, key)
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        decoder = self.decoder_identity()
        self._assert_source_key(path, key)
        return proof | {
            "source_sha256": digest,
            "video_stream_index": probe.video_stream_index,
            "decoder_identity": decoder,
            "presentation_policy": PRESENTATION_POLICY,
            "video_time_base": probe.video_time_base,
        }

    @staticmethod
    def _assert_source_key(path: Path | str, key: ProbeKey) -> None:
        stat = Path(path).stat()
        if (stat.st_size, stat.st_mtime_ns) != (key.size, key.mtime_ns):
            raise ProbeError("Source changed during presentation certification")

    @staticmethod
    def _key(path: Path | str) -> ProbeKey:
        validated = validate_video_path(path, must_exist=True)
        stat = validated.stat()
        return ProbeKey(validated, stat.st_size, stat.st_mtime_ns)

    def export_entry(self, path: Path | str) -> tuple[ProbeKey, VideoProbe] | None:
        """Return just the worker's existing metadata for this segment, without probing."""
        if not self._entries:
            return None
        try:
            key = self._key(path)
        except (OSError, ValueError):
            return None
        cached = self._entries.get(key.path)
        return cached if cached is not None and cached[0] == key else None

    def import_entry(self, path: Path | str, entry: tuple[ProbeKey, VideoProbe]) -> None:
        """Keep a worker's metadata only if the delivered file still matches."""
        try:
            key = self._key(path)
        except (OSError, ValueError):
            return
        if key == entry[0]:
            self._entries[key.path] = entry

    def get(self, path: Path | str) -> VideoProbe:
        key = self._key(path)
        cached = self._entries.get(key.path)
        if cached is not None and cached[0] == key:
            return cached[1]

        probe = self._probe(key.path)
        self._entries[key.path] = (key, probe)
        return probe

    def invalidate(self, path: Path | str) -> None:
        """Forget a path without touching the underlying media file."""
        try:
            resolved = Path(path).resolve()
        except (OSError, RuntimeError):
            return
        self._entries.pop(resolved, None)
        self._packet_entries.pop(resolved, None)

    def _video_packets(self, path: Path | str) -> dict:
        """Read selected compressed presentation timestamps, cached by file identity."""
        source = validate_video_path(path, must_exist=True)
        stat = source.stat()
        key = ProbeKey(source, stat.st_size, stat.st_mtime_ns)
        cached = self._packet_entries.get(source)
        if cached is not None and cached[0] == key:
            return cached[1]
        probe = self.get(source)
        try:
            result = subprocess.run(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-select_streams",
                    str(probe.video_stream_index),
                    "-show_packets",
                    "-show_entries",
                    "stream=time_base,start_pts,duration_ts,nb_frames:packet=pts,duration,flags",
                    "-of",
                    "json",
                    str(source),
                ],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            if result.returncode:
                raise ValueError("packet probe failed")
            data = json.loads(result.stdout)
            clock = Fraction(data["streams"][0]["time_base"])
            # MOV edit lists retain reference packets that are decoded but never
            # displayed. They cannot establish a visible frame or its cadence.
            packets = [p for p in data["packets"] if "D" not in p.get("flags", "")]
            if clock <= 0:
                raise ValueError("missing presentation clock")
            if not packets or any(type(p.get("pts")) is not int for p in packets):
                # A stream ffprobe read whose visible packets carry no timestamps
                # cannot be placed in time: evidence about these bytes (#3124).
                raise PresentationIntegrityError(
                    "no-presentation-timestamps",
                    self._presentation_identity(
                        source,
                        probe,
                        {
                            "video_visible_packets": len(packets),
                            "video_compressed_packets": len(data["packets"]),
                        },
                        key,
                    ),
                )
            packets.sort(key=itemgetter("pts"))
            if len({p["pts"] for p in packets}) != len(packets):
                raise PresentationIntegrityError(
                    "duplicate-visible-presentation-timestamps",
                    self._presentation_identity(
                        source,
                        probe,
                        {
                            "video_visible_packets": len(packets),
                            "video_compressed_packets": len(data["packets"]),
                            "video_packet_pts": [p["pts"] for p in packets],
                        },
                        key,
                    ),
                )
            value = {
                "clock": clock,
                "packets": packets,
                "all_packets": data["packets"],
                "stream": data["streams"][0],
                "key": key,
            }
            self._reconcile_video_end(source, probe, value)
            self._assert_source_key(source, key)
            self._packet_entries[source] = key, value
            return value
        except (
            OSError,
            subprocess.SubprocessError,
            KeyError,
            IndexError,
            TypeError,
            ValueError,
            ZeroDivisionError,
        ) as exc:
            raise ProbeError("Source has no verified presentation packet clock") from exc

    def _reconcile_video_end(self, source: Path, probe: VideoProbe, data: dict) -> None:
        """MOV's STTS/edit-bounded endpoint can reconcile guessed CTTS packet durations."""
        if "mov" not in (probe.container_format or "").split(","):
            return
        stream, tail = data["stream"], data["packets"][-1]
        endpoint = int(stream.get("start_pts", 0)) + int(stream["duration_ts"])
        if tail.get("duration") == endpoint - tail["pts"]:
            return
        proof = self._certify_presentation(source, probe, data)
        # Keep discarded references out of the displayed samples and cadence.
        data["packets"] = [*data["packets"][:-1], tail | {"duration": endpoint - tail["pts"]}]
        data["complete_presentation"] = proof

    def _certify_presentation(self, source, probe, data) -> dict:
        from immich_memories.processing.live_audio_tail import complete_video

        tail = data["packets"][-1]
        self._assert_source_key(source, data["key"])
        try:
            proof = complete_video(
                source, probe,
                {"pts": tail["pts"], "duration_ticks": tail.get("duration", 0),
                 "time_base": str(data["clock"])}, packets=data,
            )  # fmt: skip
        except PresentationIntegrityError as exc:
            raise PresentationIntegrityError(
                exc.reason,
                self._presentation_identity(source, probe, dict(exc.evidence), data["key"]),
            ) from exc
        except (
            OSError,
            subprocess.SubprocessError,
            KeyError,
            ValueError,
            TypeError,
            IndexError,
            ZeroDivisionError,
        ) as exc:
            raise ProbeError("Source has no verified complete presentation metadata") from exc
        return self._presentation_identity(source, probe, proof, data["key"])

    def render_frame_rate(self, path: Path | str) -> dict:
        """Preserve the densest selected cadence, independently of average metadata fps.

        Matching valid stream rates retain the CFR fast path, including true high
        rates. VFR/ambiguous sources need unique actual PTS; an average fallback
        cannot establish that a common output frame grid preserves dense motion.
        """
        probe = self.get(path)
        try:
            average = Fraction(probe.average_frame_rate or "0")
            nominal = Fraction(probe.nominal_frame_rate or "0")
        except (ValueError, ZeroDivisionError):
            average = nominal = Fraction(0)
        if average > 0 and average == nominal:
            return {"basis": "matching-stream-rates", "rate": str(average), "fps": float(average)}
        data = self._video_packets(path)
        packets, clock = data["packets"], data["clock"]
        if len(packets) < 2:
            raise ProbeError("Source has no verified presentation cadence")
        spacing = min(b["pts"] - a["pts"] for a, b in zip(packets, packets[1:], strict=False))
        rate = 1 / (spacing * clock)
        return {
            "basis": "presentation-packet-spacing",
            "rate": str(rate),
            "fps": float(rate),
            "packet_count": len(packets),
            "time_base": str(clock),
            "min_spacing_ticks": spacing,
        }

    def first_video_frame(self, path: Path | str) -> dict[str, float | int | str]:
        """Bind a declared start to the actual first presentation packet."""
        return self._video_frame(path, 0, "initial")

    def last_video_frame(self, path: Path | str) -> dict[str, float | int | str]:
        """Bind a rounded source endpoint to its actual final presentation packet."""
        return self._video_frame(path, -1, "final")

    def _video_frame(self, path: Path | str, index: int, label: str) -> dict:
        data = self._video_packets(path)
        clock, packet = data["clock"], data["packets"][index]
        ticks = packet.get("duration")
        if type(ticks) is not int or ticks <= 0:
            raise ProbeError(f"Source has no verified {label} presentation frame")
        evidence = {
            "time_base": str(clock),
            "pts": packet["pts"],
            "duration_ticks": ticks,
            "start_seconds": float(packet["pts"] * clock),
            "end_seconds": float((packet["pts"] + ticks) * clock),
            "frame_seconds": float(ticks * clock),
        }
        if index == -1 and len(data["packets"]) > 1:
            evidence["presentation_spacing_ticks"] = packet["pts"] - data["packets"][-2]["pts"]
        if index == -1 and "complete_presentation" in data:
            evidence["presentation_proof"] = data["complete_presentation"]
        return evidence

    def complete_video_presentation(self, path: Path | str) -> dict:
        """Decode complete visible samples once, bound to this cache's file identity."""
        data = self._video_packets(path)
        if "complete_presentation" not in data:
            data["complete_presentation"] = self._certify_presentation(path, self.get(path), data)
        return data["complete_presentation"]

    def quantized_segment(
        self, path: Path | str, start: float, end: float, rate: Fraction
    ) -> dict[str, float | int | str]:
        """Frames the certified trim/fps graph emits for a declared interval of this source.

        ffmpeg re-bases every packet by the container start, keeps the packets whose
        timestamp lies in ``[start, end)``, ends the segment at the first packet at or
        past ``end`` (or the last packet's end), and ``fps=...:eof_action=pass`` rounds
        that endpoint UP to the output grid. A cut inside an irregular source can
        therefore carry a whole source interval, not one output frame.
        """
        data = self._video_packets(path)
        clock, packets = data["clock"], data["packets"]
        origin = trim_ticks(self.get(path).container_start_seconds, clock)
        first_tick, end_tick = trim_ticks(start, clock) + origin, trim_ticks(end, clock) + origin
        kept = [p["pts"] for p in packets if first_tick <= p["pts"] < end_tick]
        if not kept:
            raise ProbeError("Declared interval holds no source frame")
        later = [p["pts"] for p in packets if p["pts"] >= end_tick]
        tail = packets[-1]
        if later:
            eof = later[0]
        elif type(tail.get("duration")) is int and tail["duration"] > 0:
            eof = tail["pts"] + tail["duration"]
        else:
            raise ProbeError("Source has no verified final presentation frame")
        frames = math.ceil((eof - kept[0]) * clock * rate)
        return {
            "time_base": str(clock),
            "origin_pts": origin,
            "first_pts": kept[0],
            "eof_pts": eof,
            "kept_packets": len(kept),
            "frames": frames,
            "seconds": float(Fraction(frames) / rate),
        }

    @staticmethod
    def _probe(path: Path) -> VideoProbe:
        command = [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            (
                "stream=index,codec_type,codec_name,width,height,r_frame_rate,avg_frame_rate,"
                "bit_rate,duration,start_time,time_base,color_space,color_transfer,color_primaries,"
                "bits_per_raw_sample,pix_fmt,sample_rate,channels:"
                "stream_side_data=rotation,crop_top,crop_bottom,crop_left,crop_right:"
                "format=format_name,duration,size,bit_rate,start_time"
            ),
            "-of",
            "json",
            str(path),
        ]
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise ProbeError(f"ffprobe could not inspect {path.name}") from exc
        if result.returncode != 0:
            raise ProbeError(f"ffprobe could not inspect {path.name}")
        try:
            return _parse_video_probe(json.loads(result.stdout))
        except (json.JSONDecodeError, AttributeError, TypeError, ValueError) as exc:
            raise ProbeError(f"ffprobe returned invalid metadata for {path.name}") from exc
