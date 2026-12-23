"""Prove that this machine frames a clip with a container crop as every other one does.

iPhone clips store more picture than they show: 1308x1744 out of 1440x1920, with the crop in
the MP4's `clap` box. A decode that ignores it plays the clip zoomed out by 10%, which is what
the render worker did (#3247). This writes such a clip and the same picture stored without a
border, decodes both through the app's own decoder, on the CPU and on whatever hardware it
detects, and compares the frames. It needs nothing but the installed app and FFmpeg, so it runs
in a render worker too:

    python scripts/verify_container_crop.py
    docker exec -i <worker> python - < scripts/verify_container_crop.py

Exits non-zero when any framing differs.
"""

from __future__ import annotations

import struct
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from immich_memories.processing.hardware import HWAccelCapabilities, detect_hardware_acceleration
from immich_memories.processing.hdr_utilities import (
    detect_color_primaries,
    detect_hdr_type,
    get_colorspace_filter,
)
from immich_memories.processing.probe_cache import ProbeCache
from immich_memories.processing.streaming_frame_decoder import make_decoder

CODED = (1440, 1920)
SHOWN = (1308, 1744)
ORIGIN = (66, 88)
FRAMES = 5
# Mean absolute luma difference, in 8-bit code values. Two encodes of one picture through
# two scalers stay under 2; the picture zoomed out by the crop's 10% is above 15.
TOLERANCE = 4.0

_ENCODERS = {
    "hevc": ("-c:v", "libx265", "-x265-params", "log-level=error", "-pix_fmt", "yuv420p10le",
             "-color_primaries", "bt2020", "-color_trc", "arib-std-b67", "-colorspace",
             "bt2020nc", "-color_range", "tv", "-tag:v", "hvc1"),
    "h264": ("-c:v", "libx264", "-pix_fmt", "yuv420p"),
}  # fmt: skip


@dataclass(frozen=True)
class Framing:
    """One decode of the cropped clip, against the same picture stored without a border."""

    codec: str
    target: str
    canvas: tuple[int, int]
    route: str
    difference: float

    @property
    def same(self) -> bool:
        return self.difference < TOLERANCE


def with_clean_aperture(mp4: bytes) -> bytes:
    """The MP4 with a `clap` box in its video sample entry. Its index has to follow the frames."""
    offsets = [
        2 * start + shown - coded for start, shown, coded in zip(ORIGIN, SHOWN, CODED, strict=True)
    ]
    clap = struct.pack(
        ">I4sIIIIiIiI", 40, b"clap", SHOWN[0], 1, SHOWN[1], 1, offsets[0], 2, offsets[1], 2
    )
    data = bytearray(mp4)

    def insert(start: int, end: int, path: tuple[bytes, ...]) -> bool:
        at = start
        while at < end:
            size, kind = struct.unpack(">I4s", data[at : at + 8])
            if kind == path[0]:
                body = at + (16 if kind == b"stsd" else 8)
                if len(path) == 1:
                    data[at + size : at + size] = clap
                elif not insert(body, at + size, path[1:]):
                    return False
                struct.pack_into(">I", data, at, size + len(clap))
                return True
            at += size
        return False

    boxes = (b"moov", b"trak", b"mdia", b"minf", b"stbl", b"stsd")
    if not any(insert(0, len(data), (*boxes, entry)) for entry in (b"hvc1", b"avc1")):
        raise ValueError("no video sample entry to put the crop in")
    return bytes(data)


def write_clips(folder: Path, codec: str) -> tuple[Path, Path]:
    """The clip as a phone stores it, and its shown picture alone."""
    source = f"testsrc2=size={SHOWN[0]}x{SHOWN[1]}:rate=30"
    pad = f"pad={CODED[0]}:{CODED[1]}:{ORIGIN[0]}:{ORIGIN[1]}:magenta"
    cropped, plain = folder / f"cropped-{codec}.mp4", folder / f"plain-{codec}.mp4"
    for path, filters in ((cropped, pad), (plain, "null")):
        subprocess.run(  # noqa: S603, S607 - fixed program and arguments
            ["ffmpeg", "-y", "-v", "error", "-nostdin", "-f", "lavfi", "-i", source,
             "-vf", filters, "-frames:v", "10", *_ENCODERS[codec], str(path)],
            check=True, timeout=120,
        )  # fmt: skip
    cropped.write_bytes(with_clean_aperture(cropped.read_bytes()))
    return cropped, plain


def decoded(
    path: Path, target: str, canvas: tuple[int, int], capabilities: HWAccelCapabilities | None
) -> tuple[str, np.ndarray]:
    """How the clip was decoded, and its first frames' luma in 8-bit code values."""
    cache = ProbeCache()
    context = SimpleNamespace(
        hdr_type=target,
        pix_fmt="yuv420p" if target == "sdr" else "yuv420p10le",
        clip_hdr_types=[detect_hdr_type(path, probe_cache=cache)],
        clip_primaries=[detect_color_primaries(path, probe_cache=cache)],
        colorspace_filter=get_colorspace_filter(target),
        decode_capabilities=capabilities,
    )
    clip = SimpleNamespace(path=path, duration=0.3, is_title_screen=False)
    decoder = make_decoder(
        clip, 0, *canvas, 30, context, scale_mode="blur", planar_sdr=True, probe_cache=cache,
        hdr_type=None if target == "sdr" else target, hdr_pipe_format="p010le",
    )  # fmt: skip
    command = decoder._command()
    route = "software"
    if "-hwaccel" in command:
        scaled = "scale_cuda" in str(command) or "scale_vt" in str(command)
        route = command[command.index("-hwaccel") + 1] + (
            " decode and scale" if scaled else " decode"
        )
    luma = canvas[0] * canvas[1]
    scale = 1.0 if target == "sdr" else 1 / 256  # P010 holds its ten bits at the top of sixteen.
    frames = [f.reshape(-1)[:luma].astype(np.float32) * scale for f in list(decoder)[:FRAMES]]
    if len(frames) != FRAMES:
        raise RuntimeError(f"{path.name} gave {len(frames)} of {FRAMES} frames")
    return route, np.stack(frames)


def framings(folder: Path, capabilities: HWAccelCapabilities | None) -> list[Framing]:
    """Every route on this machine, on a canvas below the source's size and one above it."""
    found = []
    for codec, targets in (("hevc", ("hlg", "sdr")), ("h264", ("sdr", "hlg"))):
        cropped, plain = write_clips(folder, codec)
        for target in targets:
            for canvas in ((1080, 1920), (2160, 3840)):
                _, reference = decoded(plain, target, canvas, None)
                for machine in (None, capabilities) if capabilities else (None,):
                    route, frames = decoded(cropped, target, canvas, machine)
                    difference = float(np.abs(frames - reference).mean())
                    found.append(Framing(codec, target, canvas, route, difference))
    return found


def main() -> int:
    version = subprocess.run(  # noqa: S607 - ffmpeg from PATH, as the app runs it
        ["ffmpeg", "-version"], capture_output=True, text=True, check=True
    ).stdout.splitlines()[0]
    capabilities = detect_hardware_acceleration()
    print(f"{version}\nhardware: {capabilities.backend.value} {capabilities.device_name}")
    with tempfile.TemporaryDirectory(prefix="immich-memories-crop-") as folder:
        results = framings(Path(folder), capabilities)
    for result in results:
        width, height = result.canvas
        verdict = "same framing" if result.same else "WRONG FRAMING"
        print(
            f"{result.codec} to {result.target} {width}x{height}, {result.route}: "
            f"{verdict} (luma differs by {result.difference:.2f})"
        )
    return 0 if all(result.same for result in results) else 1


if __name__ == "__main__":
    sys.exit(main())
