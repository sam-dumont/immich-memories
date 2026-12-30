"""How two pictures mix in a finished film: whether what lies between them is what an ordinary
film would show there."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

import numpy as np

from immich_memories.ending_timing import ENDING_SECONDS, SHORTEST_ENDING_SECONDS, fading
from tests.integration.features.hdr_films import HLG, STANDARD, colour_of, frames_of, share_of

# The light of BT.2020's red, green and blue as BT.709 has it (ITU-R BT.2087), and what they add
# to how light a colour is.
_TO_709 = np.linalg.inv([[0.6274, 0.3293, 0.0433], [0.0691, 0.9195, 0.0114], [0.0164, 0.088, 0.8956]])  # fmt: skip
_LUMA_2020 = np.array([0.2627, 0.678, 0.0593])
# How many frames the fades of these films may take.
_FADES = range(8, 20)
# And their ending.
_ENDINGS = range(int(SHORTEST_ENDING_SECONDS * 30), int(ENDING_SECONDS * 30) + 1)

# How far a frame may be from the same one of a standard film, of 255: as a whole, and in 95 of its
# 100 parts. A part is so many points wide and high: one point on a fine line differs between any
# two encodings of the same picture.
_AS_A_WHOLE, _IN_A_PART = 3, 6
_PART = 8


def video_values(codes: np.ndarray, transfer: str) -> np.ndarray:
    """Red, green and blue as ordinary video has them, 1 being white, for a film's own codes."""
    luma = (codes[..., 0] - 64) / 876
    blue, red = ((codes[..., n] - 512) / 896 for n in (1, 2))
    red_share, blue_share = (0.2126, 0.0722) if transfer == STANDARD else (0.2627, 0.0593)
    r, b = luma + 2 * (1 - red_share) * red, luma + 2 * (1 - blue_share) * blue
    g = (luma - red_share * r - blue_share * b) / (1 - red_share - blue_share)
    rgb = np.clip(np.stack([r, g, b], axis=-1), 0, 1)
    if transfer == STANDARD:
        return rgb
    if transfer == HLG:
        a, c = 0.17883277, 0.55991073
        scene = np.where(rgb <= 0.5, rgb**2 / 3, (np.exp((rgb - c) / a) + 0.28466892) / 12)
        light = 1000 / 203 * scene * np.maximum(scene @ _LUMA_2020, 1e-9)[..., None] ** 0.2
    else:
        power = rgb ** (32 / 2523)
        lifted = np.maximum(power - 3424 / 4096, 0) / (2413 / 128 - 2392 / 128 * power)
        light = 10_000 / 203 * lifted ** (16384 / 2610)
    narrow = light @ _TO_709.T
    return np.copysign(np.abs(narrow) ** (1 / 2.4), narrow)


def assert_as_in_a_standard_film(what: str, seen: np.ndarray, wanted: np.ndarray) -> None:
    """Both in ordinary video's values of 255, frame by frame."""
    assert len(seen) == len(wanted)
    count, rows, columns, _ = seen.shape
    off = (seen - wanted).reshape(count, rows // _PART, _PART, columns // _PART, _PART, 3)
    off = off.mean(axis=(2, 4))
    whole = np.abs(off.mean(axis=(1, 2, 3)))
    in_a_part = np.percentile(np.abs(off), 95, axis=(1, 2, 3))
    print(what, whole.round(1).tolist(), in_a_part.round(1).tolist())
    assert whole.max() <= _AS_A_WHOLE, whole
    assert in_a_part.max() <= _IN_A_PART, in_a_part


def way_of_mixing(film: Path, cuts: Iterable[float], transfer: str) -> float | None:
    """How the fades between plain shots of a film were mixed, all of them taken together: 0 when
    their colours go in even steps of ordinary video's values, 1 when the film's codes do.

    `cuts` are the whole seconds they lie in, which is all `runs story` tells. A shot that doesn't
    fill the screen is left out; None when no two shots do.
    """
    fades = [fade for cut in cuts if (fade := _fade(film, cut, transfer)) is not None]
    if not fades:
        return None
    ways = [float((off * apart).sum() / (apart**2).sum()) for off, apart in fades]
    print("fades", transfer, [round(way, 2) for way in ways])
    # A fade where the two ways are far apart says more than one where they hardly are.
    off, apart = (np.concatenate(both) for both in zip(*fades, strict=True))
    return float((off * apart).sum() / (apart**2).sum())


def way_to_white(film: Path, transfer: str) -> float:
    """The same for the ending: how the last picture was mixed with the white it goes to."""
    frames = frames_of(film)[-max(_ENDINGS) :]
    # Each point of the picture on its own: the last screen may show more than one photo.
    codes = frames[:, ::8, ::8].reshape(len(frames), -1, 3).astype(float)
    seen = video_values(codes, transfer)
    found = []
    for count in _ENDINGS:
        shown, first, last = seen[-count:], codes[-count], codes[-1]
        covered = np.array([fading(n / (count - 1)) for n in range(count)])[:, None, None]
        even = shown[:1] + (shown[-1:] - shown[:1]) * covered
        as_codes = video_values(first + (last - first) * covered, transfer)
        # A film short of time has a shorter ending: its length is whatever fits best, however
        # it was mixed.
        fits = min(float(np.abs(shown - way).mean()) for way in (even, as_codes))
        found.append((fits, shown - even, as_codes - even))
    _, off, apart = min(found, key=lambda one: one[0])
    return float((off * apart).sum() / (apart**2).sum())


def _fade(film: Path, cut: float, transfer: str) -> tuple[np.ndarray, np.ndarray] | None:
    """How far each frame of a fade is from even steps, and how far the film's codes, mixed as they
    are, would be. A film's codes are whole numbers, so every frame is a little off."""
    frames = frames_of(film, cut - 0.8, 2.8)
    ends = [np.array(colour_of(frames[n]), float) for n in (0, -1)]
    if min(share_of(frames[n], tuple(end), 5) for n, end in zip((0, -1), ends, strict=True)) < 0.95:
        return None
    if np.abs(ends[0] - ends[1]).max() < 5:
        return None
    seen = video_values(np.median(frames.reshape(len(frames), -1, 3), axis=1), transfer)
    first, last = video_values(np.array(ends), transfer)
    found = []
    for count in _FADES:
        share = np.arange(count + 1)[:, None] / count
        even = first + (last - first) * share
        codes = video_values(ends[0] + (ends[1] - ends[0]) * share, transfer)
        for start in range(len(seen) - count):
            shown = seen[start : start + count + 1]
            # When it starts and how long it takes is whatever fits best, however it was mixed.
            fits = min(float(np.abs(shown - way).mean()) for way in (even, codes))
            found.append((fits, shown - even, codes - even))
    _, off, apart = min(found, key=lambda one: one[0])
    return off, apart
