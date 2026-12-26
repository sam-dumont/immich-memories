"""The frosted glass privacy mode puts over every picture of a film."""

from __future__ import annotations


def privacy_blur_filter(width: int, height: int) -> str:
    """Blur, noise texture and a smoothing pass, for a picture at its size in the film.

    ``width`` and ``height`` are the film's. The strength is in film pixels, so the
    filter runs after the picture is scaled: ahead of the scaling, a 4K video in a
    full-HD film kept half of the blur a photo gets, and its shapes stayed readable.

    It looks cinematic rather than like surveillance pixelation, and follows the
    film's shorter side so portrait and landscape films match.
    """
    sigma = int(min(width, height) * 0.035)
    return f"gblur=sigma={sigma},noise=alls=15:allf=t,gblur=sigma=10"
