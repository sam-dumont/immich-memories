"""The hops a song's onsets are read at, and its spectrum at each: shared by the beat readers."""

from __future__ import annotations

from collections.abc import Iterator

import numpy as np

RATE = 48_000
# Onsets are read per hop of this many samples: about 11 ms at 48 kHz.
HOP = 512
HOPS_PER_SECOND = RATE / HOP


def hop_spectra(mono: np.ndarray, window: int, every: int = 1) -> Iterator[np.ndarray]:
    """The power spectrum of the ``window`` samples from one hop in ``every``, in blocks."""
    samples = np.lib.stride_tricks.sliding_window_view(mono.astype(np.float32), window)
    windows = samples[:: every * HOP]
    taper = np.hanning(window).astype(np.float32)
    for at in range(0, len(windows), 1024):
        yield np.square(np.abs(np.fft.rfft(windows[at : at + 1024] * taper, axis=1)))
