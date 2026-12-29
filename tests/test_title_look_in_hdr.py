"""What an opening title does to the picture behind its words looks in an HDR film as in an ordinary
one: darker, lighter in the corners, a little grain. On a graphics chip and without one."""

from __future__ import annotations

import numpy as np
import pytest

from immich_memories.processing.picture_mix import as_film_rgb, as_ordinary_rgb
from immich_memories.titles.behind_text import TEXT_DARKENING, TEXT_VIGNETTE, still_behind_text
from immich_memories.titles.kernels import init_kernels
from immich_memories.titles.renderer_kernels import KernelTitleConfig, KernelTitleRenderer

_SIZE = _WIDTH, _HEIGHT = 48, 32
# Of 255: what half a step of the tables and the film's own rounding may add up to.
_SAME = 2 / 255
_TRANSFERS = pytest.mark.parametrize("transfer", ["pq", "hlg"])


def _picture() -> np.ndarray:
    """Ordinary video's values: from black to white, beside strong colours."""
    grey = np.repeat(np.linspace(0, 1, _WIDTH, dtype=np.float32)[None, :, None], _HEIGHT, 0)
    picture = np.repeat(grey, 3, 2)
    picture[:8] = (0.9, 0.2, 0.1)
    picture[-8:] = (0.1, 0.3, 0.8)
    return picture


class _Footage:
    """The same picture on every frame."""

    blends_on_device = False

    def __init__(self, picture: np.ndarray) -> None:
        self._picture = picture

    def read_frame(self) -> np.ndarray:
        return self._picture


def _opening(picture: np.ndarray, transfer: str | None) -> KernelTitleRenderer:
    if not init_kernels():
        pytest.skip("no working kernel backend")
    return KernelTitleRenderer(
        KernelTitleConfig(
            width=_WIDTH,
            height=_HEIGHT,
            fps=10,
            duration=3.0,
            hdr=True,
            film=transfer,
            blur_radius=1,
            vignette_strength=TEXT_VIGNETTE,
            vignette_pulse=0.0,
            background_reader=_Footage(picture),
        )
    )


def _shares(frame: np.ndarray) -> np.ndarray:
    return frame.astype(np.float32) / 65535


@pytest.mark.kernel_thread
@_TRANSFERS
def test_the_device_goes_to_ordinary_values_and_back_as_the_shared_mixing_does(transfer):
    if not init_kernels():
        pytest.skip("no working kernel backend")
    from immich_memories.titles.gpu_kernel_backend import ti
    from immich_memories.titles.ordinary_kernel import OrdinaryLight

    # Close to black a table's step is a large part of so little light.
    film = np.random.default_rng(7).uniform(0.05, 1, (_HEIGHT, _WIDTH, 3)).astype(np.float32)
    frame, rest = (ti.ndarray(dtype=ti.f32, shape=film.shape) for _ in range(2))
    frame.from_numpy(film)
    light = OrdinaryLight(transfer)

    light.there(frame, rest)
    ordinary = frame.to_numpy()
    assert ordinary.min() >= 0
    assert ordinary.max() <= 1
    there = as_film_rgb(ordinary + rest.to_numpy(), transfer)
    np.testing.assert_allclose(
        there, as_film_rgb(as_ordinary_rgb(film, transfer), transfer), atol=2e-3
    )
    light.back(frame, rest)
    # Colours no ordinary screen has got, and lights far above white, come back too.
    np.testing.assert_allclose(frame.to_numpy(), film, atol=2e-3)


@pytest.mark.kernel_thread
@_TRANSFERS
@pytest.mark.parametrize("number", [5, 25], ids=["behind the words", "on its way out"])
def test_the_picture_behind_the_words_looks_as_in_an_ordinary_film(number, transfer):
    picture = _picture()
    ordinary = _opening(picture, None).render_frame(number, "")
    film = _opening(as_film_rgb(picture, transfer), transfer).render_frame(number, "")

    off = np.abs(as_ordinary_rgb(_shares(film), transfer) - _shares(ordinary))
    # Where strong colours meet, the blur before this still mixes the film's own values.
    assert np.percentile(off, 90) <= _SAME


@pytest.mark.kernel_thread
@_TRANSFERS
def test_what_is_lighter_than_white_stays_lighter_behind_the_words(transfer):
    picture = np.full((_HEIGHT, _WIDTH, 3), 1.4, np.float32)
    frame = _opening(as_film_rgb(picture, transfer), transfer).render_frame(5, "")

    middle = as_ordinary_rgb(_shares(frame), transfer)[12:20, 20:28].mean()
    assert middle == pytest.approx(1.4 - TEXT_DARKENING, abs=0.02)


@_TRANSFERS
def test_a_still_behind_the_words_has_the_same_look(transfer):
    picture = _picture()
    shown = as_ordinary_rgb(
        still_behind_text(as_film_rgb(picture, transfer), *_SIZE, transfer), transfer
    )

    across = (np.arange(_WIDTH) / (_WIDTH / 2) - 1) ** 2
    down = (np.arange(_HEIGHT) / (_HEIGHT / 2) - 1) ** 2
    lift = (TEXT_VIGNETTE * (across[None] + down[:, None]))[..., None]
    darker = np.clip(picture - TEXT_DARKENING, 0, 1)
    np.testing.assert_allclose(shown, darker + (1 - darker) * lift, atol=_SAME)
