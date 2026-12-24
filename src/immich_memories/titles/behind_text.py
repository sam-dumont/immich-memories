"""How footage looks behind an opening title's text, for both title renderers.

Kept out of `content_background`, and OpenCV out of its imports: installing the fonts loads
this package and must not need a graphics library.
"""

from __future__ import annotations

import numpy as np

from .ending_service import BLUR_DOWNSCALE, blur_sigma

#: The look of footage behind a title's text, in shares of full scale: how much darker it
#: gets, and how far its corners lift. The GPU renderer and `still_behind_text` share it.
TEXT_DARKENING = 0.15
TEXT_VIGNETTE = 0.15


def film_transfer_blur(width: int, height: int) -> tuple[int, int, list[str]]:
    """The size and FFmpeg filters of the small blurred copy `still_behind_text` enlarges.

    16 bits, because ten would band once blurred and darkened. RGB before the blur, as on the
    GPU, so saturated colours are clipped at the same point.
    """
    columns, rows = max(2, width // BLUR_DOWNSCALE), max(2, height // BLUR_DOWNSCALE)
    return (
        columns,
        rows,
        [
            "format=gbrp16le",
            f"scale={columns}:{rows}:flags=area",
            f"gblur=sigma={blur_sigma(height):.3f}",
        ],
    )


def still_behind_text(small: np.ndarray, width: int, height: int) -> np.ndarray:
    """The GPU renderer's held opening picture, for a machine that shows it as a still.

    `small` is a blurred, smaller copy: float32 RGB in the film's transfer.
    """
    import cv2

    blurred = cv2.resize(small, (width, height), interpolation=cv2.INTER_CUBIC)
    np.clip(blurred - TEXT_DARKENING, 0.0, 1.0, out=blurred)
    across = (np.arange(width, dtype=np.float32) / (width / 2) - 1.0) ** 2
    down = (np.arange(height, dtype=np.float32) / (height / 2) - 1.0) ** 2
    lift = np.minimum(1.0, TEXT_VIGNETTE * (across[None, :] + down[:, None]))[..., None]
    blurred += (1.0 - blurred) * lift
    return blurred
