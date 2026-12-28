"""HDR detection and conversion utilities."""

from __future__ import annotations

import logging
import platform
import subprocess
import sys
from array import array
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from immich_memories.processing.encoding_plan import HdrTransfer
from immich_memories.processing.memory_budget import memory_budget
from immich_memories.processing.sdr_curves import sdr_curve
from immich_memories.security import validate_video_path

if TYPE_CHECKING:
    from immich_memories.processing.probe_cache import ProbeCache

__all__ = [
    "RequiredColorConversionUnavailable",
    "detect_hdr_type",
    "detect_color_primaries",
    "get_colorspace_filter",
    "still_sdr_filter",
    "get_hdr_conversion_filter",
    "get_clip_hdr_types",
    "resolve_clip_hdr",
    "detect_dominant_hdr_transfer",
    "quality_encoder_preset",
    "quality_to_crf",
]

logger = logging.getLogger(__name__)


class RequiredColorConversionUnavailable(RuntimeError):
    """A required transfer conversion cannot be performed by this FFmpeg build."""


def detect_hdr_type(video_path: Path, *, probe_cache: ProbeCache | None = None) -> str | None:
    """Detect the HDR type of a video file.

    Cross-checks BOTH transfer function AND color primaries to avoid
    misdetecting Apple Shared Album videos (which carry bt2020nc tags
    but contain SDR content) as HDR.

    Returns:
        "hlg" for HLG (iPhone Dolby Vision 8.4)
        "pq" for HDR10/HDR10+ (Samsung, Pixel, etc.)
        None if SDR or unknown
    """
    video_path = validate_video_path(video_path, must_exist=True)
    if probe_cache is not None:
        from immich_memories.processing.probe_cache import ProbeError

        try:
            return probe_cache.get(video_path).hdr_type
        except ProbeError as exc:
            logger.debug("HDR detection failed for %s: %s", video_path, exc)
            return None
    try:
        result = subprocess.run(
            [
                "ffprobe",
                "-v",
                "quiet",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=color_transfer,color_primaries",
                "-of",
                "json",
                str(video_path),
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if result.returncode == 0:
            import json

            data = json.loads(result.stdout)
            streams = data.get("streams", [])
            if streams:
                color_trc = streams[0].get("color_transfer", "")
                primaries = streams[0].get("color_primaries", "")

                # HDR requires wide-gamut primaries — bt709 primaries
                # means the content is SDR even if transfer says otherwise
                # (common in Apple Shared Album re-encodes)
                if primaries != "bt2020":
                    return None

                if color_trc == "arib-std-b67":
                    return "hlg"
                elif color_trc in ("smpte2084", "bt2020-10", "bt2020-12"):
                    return "pq"
    except (OSError, subprocess.SubprocessError, ValueError) as e:
        logger.debug(f"HDR detection failed for {video_path}: {e}")
    return None


def detect_color_primaries(
    video_path: Path | str, *, probe_cache: ProbeCache | None = None
) -> str | None:
    """Detect the color primaries of a video file.

    Returns primaries string like "bt709", "smpte432" (Display P3),
    "bt2020", or None if detection fails.
    """
    if probe_cache is not None:
        from immich_memories.processing.probe_cache import ProbeError

        try:
            return probe_cache.get(video_path).color_primaries
        except (ProbeError, ValueError) as exc:
            logger.debug("Color primaries detection failed for %s: %s", video_path, exc)
            return None
    try:
        result = subprocess.run(
            [
                "ffprobe",
                "-v",
                "quiet",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=color_primaries",
                "-of",
                "json",
                str(video_path),
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if result.returncode == 0:
            import json

            data = json.loads(result.stdout)
            streams = data.get("streams", [])
            if streams:
                return streams[0].get("color_primaries") or None
    except (OSError, subprocess.SubprocessError, ValueError) as e:
        logger.debug(f"Color primaries detection failed for {video_path}: {e}")
    return None


def _transfer_counts(
    clips: list, probe_cache: ProbeCache | None
) -> tuple[dict[HdrTransfer, int], dict[HdrTransfer, int]]:
    counts = {HdrTransfer.HLG: 0, HdrTransfer.PQ: 0}
    # Photo animations carry the app's own PQ intermediate; the log says how many *videos* are HDR.
    videos = {HdrTransfer.HLG: 0, HdrTransfer.PQ: 0}
    for clip in clips:
        path = clip.path if hasattr(clip, "path") else clip
        hdr_type = (
            detect_hdr_type(path, probe_cache=probe_cache)
            if probe_cache is not None
            else detect_hdr_type(path)
        )
        if hdr_type in {HdrTransfer.HLG.value, HdrTransfer.PQ.value}:
            transfer = HdrTransfer(hdr_type)
            counts[transfer] += 1
            videos[transfer] += not getattr(clip, "is_photo", False)
    return counts, videos


def hdr_transfer_votes(clips: list, *, probe_cache: ProbeCache | None = None) -> tuple[int, int]:
    """How many of ``clips`` are HLG and how many PQ, by their tags."""
    counts, _videos = _transfer_counts(clips, probe_cache)
    return counts[HdrTransfer.HLG], counts[HdrTransfer.PQ]


def dominant_transfer(hlg: int, pq: int) -> HdrTransfer:
    """PQ when it outnumbers HLG, else HLG when there is any, else none."""
    if pq > hlg:
        return HdrTransfer.PQ
    return HdrTransfer.HLG if hlg > 0 else HdrTransfer.NONE


def detect_dominant_hdr_transfer(
    clips: list, *, probe_cache: ProbeCache | None = None
) -> HdrTransfer:
    """Return the exact dominant source transfer, or NONE for all-SDR input."""
    counts, videos = _transfer_counts(clips, probe_cache)
    transfer = dominant_transfer(counts[HdrTransfer.HLG], counts[HdrTransfer.PQ])
    if transfer is HdrTransfer.PQ and videos[HdrTransfer.PQ]:
        logger.info("Detected HDR10/PQ format - %d video clips", videos[HdrTransfer.PQ])
    elif transfer is HdrTransfer.HLG and videos[HdrTransfer.HLG]:
        logger.info("Detected HLG format - %d video clips", videos[HdrTransfer.HLG])
    return transfer


def hdr_source_names(clips: list, *, probe_cache: ProbeCache | None = None) -> list[str]:
    """The clips that are HDR in the library itself, by asset id (or file name).

    A still is rendered into a PQ intermediate by the app, so its tag says nothing
    about the photo: only a gain-mapped still counts. Title cards are the app's own.
    """
    names: list[str] = []
    for clip in clips:
        if getattr(clip, "is_title_screen", False):
            continue
        if getattr(clip, "is_photo", False):
            is_hdr = getattr(clip, "gain_map_hdr", False)
        else:
            path = clip.path if hasattr(clip, "path") else clip
            is_hdr = (
                detect_hdr_type(path, probe_cache=probe_cache)
                if probe_cache is not None
                else detect_hdr_type(path)
            ) is not None
        if is_hdr:
            names.append(getattr(clip, "asset_id", "") or Path(str(clip.path)).name)
    return names


# The RGB to Y'CbCr step for every rendered-RGB path into the film: full-range
# RGB in, BT.709 limited range out, matching the bt709 tags set on the stream.
# A bare format=yuv420p uses swscale's BT.601 default instead (#2726).
RGB_TO_BT709_TV = "scale=in_range=full:out_color_matrix=bt709:out_range=tv"


# A dip's colour on the 10-bit luma scale, per transfer: the white a title card's
# white lands on once converted (`titles.encoding.title_color_filter`, reference
# white at 203 nits), so a dip and the ending's fade are the same white.
WHITE_10BIT = {"hlg": 721, "pq": 573, "sdr": 940}


def get_colorspace_filter(hdr_type: str) -> str:
    """Get the setparams filter string for the given HDR type.

    Args:
        hdr_type: "hlg" for HLG, "pq" for HDR10/HDR10+

    Returns:
        FFmpeg setparams filter string
    """
    if hdr_type in ("sdr", HdrTransfer.NONE.value):
        return ",setparams=colorspace=bt709:color_primaries=bt709:color_trc=bt709"
    if hdr_type == "pq":
        # HDR10/HDR10+ (Samsung, Pixel, etc.) - uses PQ/SMPTE2084 transfer
        return ",setparams=colorspace=bt2020nc:color_primaries=bt2020:color_trc=smpte2084"
    # HLG (iPhone Dolby Vision 8.4) - uses ARIB STD-B67 transfer
    return ",setparams=colorspace=bt2020nc:color_primaries=bt2020:color_trc=arib-std-b67"


_zscale_cache: bool | None = None


def check_zscale_available() -> bool:
    """Return True if FFmpeg has the zscale filter available. Result is cached."""
    global _zscale_cache  # noqa: PLW0603
    if _zscale_cache is not None:
        return _zscale_cache
    try:
        result = subprocess.run(
            ["ffmpeg", "-hide_banner", "-filters"],
            capture_output=True,
            text=True,
        )
        _zscale_cache = "zscale" in result.stdout
    except (OSError, subprocess.SubprocessError, ValueError):
        _zscale_cache = False
    return _zscale_cache


def how_to_get_zscale() -> str:
    """What to do about an FFmpeg without the zscale filter, on this kind of machine."""
    if platform.system() == "Darwin":
        return (
            "Install one that has it: brew install ffmpeg-full, "
            "then put $(brew --prefix ffmpeg-full)/bin first on your PATH"
        )
    return (
        "Install one that has it (built with libzimg), like the "
        "ffmpeg package of Debian or Ubuntu, or use the Docker image"
    )


_SDR_PQ_FILTER = (
    "zscale=tin=bt709:t=smpte2084:pin=bt709:p=bt2020:min=bt709:m=bt2020nc"
    ":rin=tv:r=tv:npl=203:agamma="
)


@cache
def _sdr_pq_fast_gamma_qualified() -> bool:
    # zimg approximation error varies between CPU/build paths. Qualify pixels,
    # not an OS/version name, and pay for the small probe only once per process.
    sources = (
        "testsrc2=size=256x144:rate=1,format=yuv420p10le[a];"
        "smptehdbars=size=256x144:rate=1,format=yuv420p10le[b];"
        "nullsrc=size=256x144:rate=1,format=yuv420p10le,"
        "geq=lum=64+876*X/W:cb=512:cr=512[c];[a][b][c]vstack=inputs=3"
    )
    graph = (
        f"[0:v]split[reference][candidate];[reference]{_SDR_PQ_FILTER}false[r];"
        f"[candidate]{_SDR_PQ_FILTER}true[c];[r][c]vstack,format=yuv420p10le"
    )
    try:
        result = subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                sources,
                "-filter_complex",
                graph,
                "-frames:v",
                "1",
                "-f",
                "rawvideo",
                "-",
            ],
            capture_output=True,
            check=True,
            timeout=5,
        )
        values = array("H", result.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        return False
    pixels = 256 * 432
    if len(values) != pixels * 3:
        return False
    if sys.byteorder != "little":
        values.byteswap()
    offset = total_error = 0
    for count in (pixels, pixels // 4, pixels // 4):
        reference = values[offset : offset + count]
        candidate = values[offset + count : offset + 2 * count]
        for original, approximate in zip(reference, candidate, strict=True):
            error = abs(original - approximate)
            if error > 8:
                return False
            total_error += error
        offset += 2 * count
    return total_error / (pixels * 3 // 2) < 0.03


def _get_sdr_to_hdr_filter(
    target_type: str,
    source_primaries: str | None,
    has_zscale: bool,
) -> str:
    """Return the required zscale filter string for SDR-to-HDR conversion.

    Keep reference white and TV range explicit. HLG needs display-referred
    gamma: zimg changes that operation when approximate gamma is enabled.
    """
    if not has_zscale:
        raise RuntimeError("zscale is required for SDR-to-HDR transfer conversion")
    src_pri = source_primaries or "bt709"
    src_matrix = "bt709" if src_pri in ("bt709", "smpte432") else src_pri
    if target_type == "hlg":
        logger.debug(f"Converting SDR ({src_pri}) -> HLG")
        return (
            f",zscale=tin=bt709:t=arib-std-b67"
            f":pin={src_pri}:p=bt2020:min={src_matrix}:m=bt2020nc"
            f":rin=tv:r=tv:npl=203:agamma=false"
        )
    if target_type == "pq":
        logger.debug(f"Converting SDR ({src_pri}) -> PQ/HDR10")
        # Only the measured BT.709 SDR→PQ path may use the fast approximation.
        # Unknown primaries retain the reference path, even when defaulting to 709.
        approximate_gamma = (
            "true" if source_primaries == "bt709" and _sdr_pq_fast_gamma_qualified() else "false"
        )
        return (
            f",zscale=tin=bt709:t=smpte2084"
            f":pin={src_pri}:p=bt2020:min={src_matrix}:m=bt2020nc"
            f":rin=tv:r=tv:npl=203:agamma={approximate_gamma}"
        )
    return ""


def _get_hdr_to_hdr_filter(source_type: str, target_type: str, has_zscale: bool) -> str:
    """Return the required zscale filter string for HLG<->PQ conversion."""
    if not has_zscale:
        raise RuntimeError("zscale is required for HDR transfer conversion")
    if source_type == "hlg" and target_type == "pq":
        # A 4K float RGB intermediate adds about 110 MB per decoder. Preserve
        # the existing 3 GiB software-4K budget, which has two active decoders.
        budget = memory_budget()
        if budget is not None and budget.size < 4 * 2**30:
            return (
                ",zscale=tin=arib-std-b67:t=smpte2084"
                ":pin=bt2020:p=bt2020:min=bt2020nc:m=bt2020nc"
                ":npl=203:agamma=false"
            )
        # Approximate HLG gamma changes its display transform. Keep that step
        # accurate and approximate only the final linear-to-PQ transfer.
        return (
            ",zscale=tin=arib-std-b67:t=linear"
            ":pin=bt2020:p=bt2020:min=bt2020nc:m=gbr:npl=203:agamma=false"
            ",format=gbrpf32le,zscale=tin=linear:t=smpte2084"
            ":pin=bt2020:p=bt2020:min=gbr:m=bt2020nc:npl=203:agamma=true"
        )
    if source_type == "pq" and target_type == "hlg":
        return (
            ",zscale=tin=smpte2084:t=arib-std-b67"
            ":pin=bt2020:p=bt2020:min=bt2020nc:m=bt2020nc"
            ":npl=203:agamma=false"
        )
    return ""


def _get_hdr_to_sdr_filter(source_type: str, has_zscale: bool) -> str:
    """Return a deterministic HDR-to-BT.709 tone-map filter."""
    if not has_zscale:
        raise RuntimeError("zscale is required for HDR-to-SDR tone mapping")
    transfer = "smpte2084" if source_type == "pq" else "arib-std-b67"
    curve = sdr_curve(source_type)
    return (
        f",zscale=t=linear:tin={transfer}:pin=bt2020:min=bt2020nc:rin=tv:npl={curve.white_nits:g}"
        f",format=gbrpf32le,{curve.filter}"
        # WHY sRGB's curve: photos reach the film with theirs (`photo_pipeline._SDR_CHAIN`), and
        # BT.1886's pure power would leave a video's shadows lighter than a photo's.
        ",zscale=t=iec61966-2-1:p=bt709:m=bt709:r=tv"
        ",setparams=color_trc=bt709,format=yuv420p"
    )


def get_hdr_conversion_filter(
    source_type: str | None,
    target_type: str,
    source_primaries: str | None = None,
    *,
    required: bool = False,
) -> str:
    """Get filter to convert between HDR formats (HLG <-> PQ) or SDR -> HDR.

    Uses zscale for proper colorspace and transfer function conversion.
    Raises when zscale is unavailable for a required transfer conversion.

    Args:
        source_type: Source HDR type ("hlg", "pq", "sdr", or None for unknown)
        target_type: Target dynamic range ("hlg", "pq", or "sdr")
        source_primaries: Source color primaries (e.g. "bt709", "smpte432" for
            Display P3). When None, defaults to "bt709" for SDR sources.
        required: Raise a typed error instead of returning an empty filter when
            conversion is required but zscale is unavailable.

    Returns:
        FFmpeg filter string for conversion, or empty string if no conversion needed
    """
    normalized_source = (
        "sdr" if source_type is None or source_type == HdrTransfer.NONE.value else source_type
    )
    if normalized_source == target_type:
        return ""

    has_zscale = check_zscale_available()
    if required and not has_zscale:
        raise RequiredColorConversionUnavailable(
            f"Required {normalized_source}-to-{target_type} color conversion "
            f"needs FFmpeg with the zscale filter. {how_to_get_zscale()}"
        )

    if target_type == "sdr":
        return _get_hdr_to_sdr_filter(normalized_source, has_zscale)

    if normalized_source == "sdr":
        return _get_sdr_to_hdr_filter(target_type, source_primaries, has_zscale)

    return _get_hdr_to_hdr_filter(normalized_source, target_type, has_zscale)


def still_sdr_filter(video_path: Path) -> str:
    """The film's HDR-to-SDR tone map for one still frame, or "" for an SDR video.

    A JPEG carries no HDR, so a frame decoded raw from an HLG or PQ video comes out washed
    out. Same detection and same filter as the film's own conversion; without zscale the
    frame is decoded as it was before, never refused.
    """
    hdr_type = detect_hdr_type(video_path)
    if hdr_type is None:
        return ""
    try:
        return get_hdr_conversion_filter(hdr_type, "sdr").lstrip(",")
    except RuntimeError:
        logger.warning("No zscale in this FFmpeg: a still from an HDR video is not tone-mapped")
        return ""


def get_clip_hdr_types(clips: list, *, probe_cache: ProbeCache | None = None) -> list[str | None]:
    """Get HDR type for each clip in the list.

    Returns:
        List of HDR types ("hlg", "pq", or None) for each clip
    """
    hdr_types = []
    for clip in clips:
        path = clip.path if hasattr(clip, "path") else clip
        hdr_type = (
            detect_hdr_type(path, probe_cache=probe_cache)
            if probe_cache is not None
            else detect_hdr_type(path)
        )
        hdr_types.append(hdr_type)
    return hdr_types


# Points on the libx265 reference curve, measured on the owner's film at 1080p60
# and — for balanced — confirmed by eye on gradients. See rate_control.py for how
# every other encoder is calibrated to reproduce the same picture.
#
#   high      CRF 18   SSIM 0.99169   4.6 Mbps   ~35 MB/min
#   balanced  CRF 24   SSIM 0.98451   1.6 Mbps   ~12 MB/min
#
# `high` used to mean CRF 12, which is not a quality choice: SSIM is already past
# 0.999 by CRF 18, so CRF 12 bought nothing visible and asked VideoToolbox for
# 76 Mbps. That is where the 645 MB two-minute films came from. A memory film is
# watched, not archived for remastering, so the ladder tops out where the curve
# stops paying.
#
# There is deliberately no tier below balanced. The obvious candidate, ~0.980,
# bands on gradients on real content, and a preset that visibly breaks up skies
# is not worth shipping to save a few megabytes. `fast` therefore keeps the
# balanced picture and buys its speed from the encoder preset instead, which is
# what the name promises and the only thing it can honestly trade.
_QUALITY_CRF = {
    "high": 18,
    "balanced": 24,
    "fast": 24,
    # Retired names, kept loading.
    "medium": 24,
    "low": 24,
}

_DEFAULT_QUALITY_CRF = _QUALITY_CRF["balanced"]

# `output.quality: fast` means the balanced picture as quickly as the backend
# can produce it, so it drives the encoder effort preset too. A table rather
# than a branch, to match `_QUALITY_CRF` beside it: both answer "what does this
# tier imply", and a tier with no opinion is simply absent.
EncoderPreset = Literal["fast", "balanced", "quality"]
_QUALITY_ENCODER_PRESET: dict[str, EncoderPreset] = {"fast": "fast"}


def quality_encoder_preset(quality: str, configured_preset: EncoderPreset) -> EncoderPreset:
    """The encoder effort preset a quality tier implies.

    Only `fast` has an opinion: it is the one tier defined by speed rather than
    by a point on the quality curve, so it overrides the configured preset.
    """
    return _QUALITY_ENCODER_PRESET.get(quality, configured_preset)


def quality_to_crf(quality: str) -> int:
    """Map a quality preset to its point on the libx265 reference CRF scale.

    Lower CRF = higher quality = bigger file. `medium` and `low` are retired
    names that now resolve to the balanced picture.
    """
    return _QUALITY_CRF.get(quality, _DEFAULT_QUALITY_CRF)


def clip_transfer(
    clip_idx: int, ctx: Any | None, hdr_type: str | None
) -> tuple[str | None, str, str | None]:
    """A clip's source transfer, the film's target transfer and the clip's primaries."""
    target_type = hdr_type or "sdr"
    if ctx is None:
        return None, target_type, None
    clip_hdr_types = getattr(ctx, "clip_hdr_types", [])
    clip_primaries = getattr(ctx, "clip_primaries", [])
    return (
        clip_hdr_types[clip_idx] if clip_idx < len(clip_hdr_types) else None,
        getattr(ctx, "hdr_type", target_type),
        clip_primaries[clip_idx] if clip_idx < len(clip_primaries) else None,
    )


def resolve_clip_hdr(
    clip_idx: int, ctx: Any | None, hdr_type: str | None
) -> tuple[str, str, str, str, bool]:
    """Resolve per-clip HDR settings from AssemblyContext.

    Returns (hdr_conversion, colorspace_filter, output_pix_fmt, sdr_to_hdr_filter, clip_is_hdr).
    """
    source_type, target_type, source_primaries = clip_transfer(clip_idx, ctx, hdr_type)
    output_pix_fmt = ""
    colorspace_filter = get_colorspace_filter(target_type)

    if ctx is not None:
        pix_fmt = getattr(ctx, "pix_fmt", "")
        output_pix_fmt = f",format={pix_fmt}" if pix_fmt else ""
        colorspace_filter = getattr(ctx, "colorspace_filter", "") or get_colorspace_filter(
            target_type
        )

    clip_is_hdr = source_type in {HdrTransfer.HLG.value, HdrTransfer.PQ.value}
    normalized_source = source_type or "sdr"
    hdr_conversion = get_hdr_conversion_filter(
        normalized_source,
        target_type,
        source_primaries=source_primaries,
        required=True,
    )
    return hdr_conversion, colorspace_filter, output_pix_fmt, "", clip_is_hdr
