"""Video encoding utilities and resolution helpers for title screens.

This module provides:
- Encoding arguments derived from the resolved output plan
- Resolution lookups for different orientations (landscape, portrait, square)
- HLG/HDR colorspace metadata for concat compatibility
"""

from __future__ import annotations

import numpy as np

from immich_memories.processing.clip_encoder import encoder_args_for_plan
from immich_memories.processing.encoding_plan import EncodingPlan, HdrTransfer, OutputCodec
from immich_memories.processing.hdr_utilities import (
    RGB_TO_BT709_TV,
    get_colorspace_filter,
    get_hdr_conversion_filter,
)

from .colors import HDR_GRAPHICS_WHITE


def standalone_title_encoding_plan() -> EncodingPlan:
    """Return the explicit SDR/H.264 contract for standalone title commands."""
    return EncodingPlan(
        codec=OutputCodec.H264,
        encoder="libx264",
        encoder_args=("-preset", "fast", "-crf", "17"),
        target_transfer=HdrTransfer.NONE,
        tone_map_to_sdr=False,
        pixel_format="yuv420p",
        container="mp4",
        crf=17,
    )


def title_encoder_args(plan: EncodingPlan) -> list[str]:
    """Build title-video FFmpeg arguments from an already-resolved plan."""
    return encoder_args_for_plan(plan)


def frames_in_film_transfer(plan: EncodingPlan, frame_transfer: HdrTransfer) -> bool:
    """Whether title frames already hold the film's HDR values.

    They do when they are drawn over a clip's pre-render, and then nothing converts them:
    `title_color_filter` is for frames drawn in SDR.
    """
    return plan.hdr and frame_transfer is plan.target_transfer


# How light the letters of a title or a card over a picture are in an HDR film, PQ and HLG alike:
# a touch lighter than the film's own white, which is 203 nits. Over a picture so light that they
# would turn grey they stay this many times as light as it, up to the most HLG can show.
WORDS_NITS, _WORDS_STEP, _WORDS_MOST = 300.0, 2.5, 1000.0


def words_nits(behind: float) -> float:
    """How light the letters are over a picture that is this light."""
    return min(max(WORDS_NITS, _WORDS_STEP * behind), _WORDS_MOST)


def words_white(frame_transfer: HdrTransfer, nits: float = WORDS_NITS) -> int:
    """The brightest a neutral letter this light is drawn in frames of this transfer, of 255.

    Frames drawn in SDR and converted later keep the ceiling they have."""
    if frame_transfer is HdrTransfer.NONE:
        return HDR_GRAPHICS_WHITE
    # WHY here: OpenCV is not loaded for the fonts, which import this package.
    from immich_memories.processing.film_light import as_film

    grey = np.array([(nits / 203) ** (1 / 2.4)])
    return round(255 * float(as_film(grey, frame_transfer.value)[0]))


def title_color_filter(plan: EncodingPlan, *, rgb_input: bool = True) -> str:
    """Convert rendered SDR/RGB title pixels to the plan's exact transfer."""
    target = plan.target_transfer.value if plan.hdr else "sdr"
    parts: list[str] = []
    if rgb_input:
        # WHY: HDR GPU frames arrive as rgb48le. Preserve their bit depth
        # and chroma until zscale applies the SDR-to-HLG/PQ transfer; an 8-bit
        # yuv420p intermediate would create banding in a nominal Main10 title.
        #
        # WHY (#2726): a bare format= makes swscale convert with its BT.601
        # default while the stream is tagged BT.709 (and zscale reads it as
        # BT.709), so saturated colours shifted: pure red decoded as 255,24,0.
        # Name the matrix and range so the pixels match the tags.
        parts.append(f"{RGB_TO_BT709_TV},format={'yuv444p16le' if plan.hdr else 'yuv420p'}")
    conversion = get_hdr_conversion_filter(
        "sdr",
        target,
        source_primaries="bt709",
        required=True,
    )
    if conversion:
        parts.append(conversion.removeprefix(","))
    parts.extend(
        (
            get_colorspace_filter(target).removeprefix(","),
            f"format={plan.pixel_format}",
        )
    )
    return ",".join(parts)


# Standard resolutions for each orientation
ORIENTATION_RESOLUTIONS: dict[str, dict[str, tuple[int, int]]] = {
    "landscape": {
        "720p": (1280, 720),
        "1080p": (1920, 1080),
        "4k": (3840, 2160),
    },
    "portrait": {
        "720p": (720, 1280),
        "1080p": (1080, 1920),
        "4k": (2160, 3840),
    },
    "square": {
        "720p": (720, 720),
        "1080p": (1080, 1080),
        "4k": (2160, 2160),
    },
}


def get_resolution_for_orientation(
    orientation: str,
    resolution: str = "1080p",
) -> tuple[int, int]:
    """Get the appropriate resolution for an orientation.

    Args:
        orientation: One of "landscape", "portrait", "square".
        resolution: One of "720p", "1080p", "4k".

    Returns:
        Tuple of (width, height) for the given orientation and resolution.
    """
    if orientation not in ORIENTATION_RESOLUTIONS:
        orientation = "landscape"
    if resolution not in ORIENTATION_RESOLUTIONS[orientation]:
        resolution = "1080p"
    return ORIENTATION_RESOLUTIONS[orientation][resolution]
