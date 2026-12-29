"""GPU-accelerated title screen renderer.

Cross-platform GPU acceleration (Metal/CUDA/Vulkan/CPU fallback) for title
rendering with gradients, blur, vignette, bokeh particles, and SDF text.
~15-60x faster than PIL renderer. See kernels.py for GPU kernels,
kernel_particles.py for particle state, kernel_text.py for text.

Note: This module does NOT use 'from __future__ import annotations'
because kernel signatures need actual type objects, not string annotations.
"""

import logging
import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from immich_memories.ending_timing import fading, softening

# Import module for runtime access to compiled kernels.
# Kernels are initially None and compiled lazily by init_kernels().
# Direct `from .kernels import _func` would capture None at import time,
# so we access them as `kernels._func` at call time instead.
from . import kernels
from .behind_text import TEXT_DARKENING
from .colors import HDR_GRAPHICS_WHITE
from .content_background import REVEAL_SECONDS
from .kernel_blur import AnimatedBlur
from .kernel_particles import ParticleField
from .kernel_text import TitleTextRenderer
from .kernels import (
    KERNELS_AVAILABLE as KERNELS_AVAILABLE,
)
from .kernels import (
    create_gaussian_kernel,
    hex_to_rgb,
    kernels_available,
)
from .kernels import (
    init_kernels as init_kernels,
)
from .ordinary_kernel import OrdinaryLight
from .text_layout import DEFAULT_GAP_RATIO

logger = logging.getLogger(__name__)


# =============================================================================
# Configuration
# =============================================================================


@dataclass
class KernelTitleConfig:
    """Configuration for the GPU title renderer."""

    width: int = 1920
    height: int = 1080
    fps: float = 30.0
    duration: float = 3.5

    bg_color1: str = "#1A1A2E"
    bg_color2: str = "#16213E"
    gradient_angle: float = 135.0
    gradient_type: str = "linear"

    gradient_rotation: float = 10.0
    color_pulse_amount: float = 0.03
    vignette_strength: float = 0.3
    vignette_pulse: float = 0.05

    # Noise/grain texture for organic look
    enable_noise: bool = True
    noise_intensity: float = 0.025  # Subtle grain

    # Aurora/mesh gradient (alternative to linear/radial)
    # When gradient_type="aurora", uses multiple soft color blobs
    aurora_colors: list = None  # List of hex colors for blobs, uses gradient colors if None

    enable_bokeh: bool = True
    bokeh_count: int = 15  # Moderate number of circles
    bokeh_size_range: tuple[float, float] = (0.12, 0.28)  # Large soft circles
    bokeh_opacity_range: tuple[float, float] = (0.05, 0.15)  # Subtle on dark backgrounds
    bokeh_drift_speed: float = 0.3
    bokeh_color: tuple[float, float, float] = (1.0, 0.98, 0.92)  # Warm white glow

    # Birthday celebration mode with fireworks
    is_birthday: bool = False
    birthday_colors: list = None  # Will use defaults if None

    # Fireworks settings (used when is_birthday=True)
    fireworks_burst_count: int = 12  # Number of firework bursts
    fireworks_particles_per_burst: int = 100  # Particles per burst
    fireworks_gravity: float = 0.25  # Gravity strength (pixels per frame^2)
    fireworks_friction: float = 0.985  # Velocity decay per frame

    blur_radius: int = 20

    text_color: str = "#FFFFFF"
    title_size_ratio: float = 0.12
    subtitle_size_ratio: float = 0.06
    # Ink kept between the title block and the subtitle block, in title heights.
    # See text_layout.DEFAULT_GAP_RATIO for where the number comes from.
    title_subtitle_gap_ratio: float = DEFAULT_GAP_RATIO
    font_family: str = "Montserrat"
    use_sdf_text: bool = False  # PIL text = pixel-sharp (matches map titles)
    enable_shadow: bool = False
    shadow_offset_ratio: float = 0.004  # Only used if shadow re-enabled
    shadow_opacity: float = 0.35

    # Fine lines around the title's letters in this colour, for a title on a light map.
    rim_color: str | None = None

    fade_in_duration: float = 0.6
    fade_out_duration: float = 1.0
    slide_distance: int = 50
    scale_from: float = 0.85
    stagger_delay: float = 0.12

    # Custom background image (numpy float32 array, overrides gradient)
    # Used for map frames -- the map is rendered once, then used as static background
    background_image: np.ndarray | None = None

    # Per-frame background reader for slow-motion content-backed titles.
    # When set, read_frame() is called each frame instead of using static background_image.
    background_reader: Any | None = None

    # HDR output: when True, renderer outputs uint16 (65535 scale) instead of uint8
    hdr: bool = False
    # An HLG film's conversion: set, the uint16 frames leave the renderer already in
    # HLG rather than in SDR for FFmpeg to convert on every frame (#2709).
    hlg: Any | None = None

    # The HDR film whose own values the frames hold already, "pq" or "hlg".
    film: str | None = None
    # The brightest a neutral letter is drawn there, of 255.
    words_white: int = HDR_GRAPHICS_WHITE

    # Reverse blur: for ending screens — blur increases instead of decreasing
    reverse_blur: bool = False

    _bokeh_particles: np.ndarray = field(default_factory=lambda: np.array([]))
    _bokeh_seed: int = 42


def _deblur_mix(progress: float, cfg: KernelTitleConfig) -> float:
    """How much of the blurred background this frame shows, 0 to 1.

    Flat at 1.0 for most of a title -- the last second of an opening ramps it
    away, the first part of an ending ramps it in -- which is what makes the
    blurred buffer worth holding on to.
    """
    transition_duration = REVEAL_SECONDS
    if cfg.reverse_blur:
        return softening(progress)

    deblur_start = 1.0 - (transition_duration / cfg.duration)
    if progress < deblur_start:
        return 1.0
    t = (progress - deblur_start) / (1.0 - deblur_start)
    return 1.0 - (3 * t * t - 2 * t * t * t)


# =============================================================================
# Main Renderer Class
# =============================================================================


class KernelTitleRenderer:
    """GPU-accelerated title renderer.

    Pre-allocates GPU buffers and compiles kernels on first use.
    Subsequent renders reuse the compiled kernels for maximum performance.
    Particle state and text compositing are delegated to ParticleField and
    TitleTextRenderer; this class owns the background and the frame pipeline.
    """

    def __init__(
        self,
        config: KernelTitleConfig | None = None,
        *,
        animated_blur: AnimatedBlur | None = None,
    ):
        """Initialize renderer with configuration.

        `animated_blur` replaces the blur behind the animated deblur. The
        renderer builds its own when it first needs one; passing a different
        one is how the pixel tests render the same title with the decimation
        and the frame reuse switched off.
        """
        if not kernels_available():
            raise RuntimeError(
                "No title kernel library available. "
                "Install with: pip install 'immich-memories[gpu]'"
            )

        self.config = config or KernelTitleConfig()
        self.total_frames = int(self.config.fps * self.config.duration)

        h, w = self.config.height, self.config.width
        # WHY: GPU-resident buffers (ti.ndarray) eliminate implicit CPU↔GPU
        # transfers. Kernels operate on device memory; only background-in
        # and uint8-out cross the bus. See issue #164.
        from .kernels import GPUBuffers

        self.gpu = GPUBuffers(h, w, hdr=self.config.hdr)
        # Interpolate native SDR/HDR sources on device in a bounded window.
        # Readers without compatible sources retain the NumPy fallback.
        reader = self.config.background_reader
        on_device = reader is not None and getattr(reader, "blends_on_device", True)
        frames: list = (getattr(reader, "source_frames", None) or []) if on_device else []
        self._sources_resident = bool(frames) and self.gpu.load_sources(frames)
        if self._sources_resident:
            logger.debug("Slow-mo sources: %d frames, at most four resident on device", len(frames))

        self._blur_kernel_np = create_gaussian_kernel(self.config.blur_radius)
        self._animated_blur = animated_blur
        self._light: OrdinaryLight | None = None

        self.color1 = hex_to_rgb(self.config.bg_color1)
        self.color2 = hex_to_rgb(self.config.bg_color2)

        self.particles = ParticleField(self.config, seed=self.config._bokeh_seed)
        self.text = TitleTextRenderer(self.config, self.gpu)

        logger.info(
            f"KernelTitleRenderer initialized: {w}x{h} @ {self.config.fps}fps "
            f"(SDF: {self.text.use_sdf})"
        )

    def render_frame(
        self,
        frame_number: int,
        title: str,
        subtitle: str | None = None,
        *,
        fade_from_white: bool = False,
        fade_to_white: bool = False,
        fade_color: str = "white",
    ) -> np.ndarray:
        """Render and optionally fade a frame, with one final device readback."""
        t = frame_number / self.config.fps
        cfg = self.config
        # An ending's last frame is the end of its move; an opening's is one before the clip.
        steps = max(1, self.total_frames - 1) if cfg.reverse_blur else self.total_frames
        progress = frame_number / steps

        # 1. Background into the frame buffer
        has_animated_bg = self._load_background(cfg, t, progress)

        # 2. Blur (GPU→GPU, no transfers)
        if has_animated_bg:
            self._apply_animated_deblur(progress, cfg)
        elif cfg.blur_radius > 0:
            kernels.compiled_gaussian_blur_h(
                self.gpu.frame, self.gpu.temp, self._blur_kernel_np, cfg.blur_radius
            )
            kernels.compiled_gaussian_blur_v(
                self.gpu.temp, self.gpu.frame, self._blur_kernel_np, cfg.blur_radius
            )

        # WHY: a content-backed title hard-cuts to its clip, so the sharp end
        # of the deblur must be the clip itself. The look (vignette, grain,
        # bokeh) belongs to the blurred picture and leaves with the blur;
        # left on, it snapped off at the cut and the picture visibly jumped.
        # An ending has none of it: the picture softens and goes to the fade colour.
        look = _deblur_mix(progress, cfg) if has_animated_bg else 1.0
        if cfg.reverse_blur:
            look = 0.0

        # 3 to 5. What a title does to the picture behind its words
        self._apply_look(look, frame_number, progress, footage=has_animated_bg)

        # 6. Text (GPU)
        self.text.render(t, progress, title, subtitle)

        # 7. Finalize on GPU: clip + scale + convert, then single GPU→CPU readback
        max_val = 65535.0 if cfg.hdr else 255.0
        fade_in = self._fade_in(frame_number) if fade_from_white else 1.0
        fade_out = self._fade_out(frame_number, progress) if fade_to_white else 0.0
        if cfg.hlg is not None:
            from immich_memories.titles.hlg_frames import finalize_to_hlg

            finalize_to_hlg(
                self.gpu.frame,
                self.gpu.output,
                cfg.hlg,
                fade_in=fade_in,
                fade_out=fade_out,
                fade_color=fade_color,
            )
            return self.gpu.read_output()
        if cfg.film is not None:
            # WHY here: OpenCV is not loaded for the fonts, which import this package.
            from immich_memories.processing.picture_mix import OrdinaryRgb

            kernels.finalize_to_output(self.gpu.frame, self.gpu.output, max_val)
            kept = fade_in * (1.0 - fade_out)
            return OrdinaryRgb(cfg.film).faded(self.gpu.read_output(), kept, fade_color)
        kernels.finalize_to_output(
            self.gpu.frame,
            self.gpu.output,
            max_val,
            fade_in=fade_in,
            fade_out=fade_out,
            fade_color=fade_color,
        )
        return self.gpu.read_output()

    def _apply_look(self, look: float, frame_number: int, progress: float, *, footage: bool):
        """Darker, lighter in the corners, grain and bokeh: so much of it, on a gradient or on
        footage. It is made for ordinary video, so an HDR film's picture goes there and back."""
        cfg = self.config
        ordinary = self._ordinary_light(cfg) if footage and look > 0 else None
        if ordinary is not None:
            ordinary.there(self.gpu.frame, self.gpu.temp)

        # 3. Darker behind the words, or the gradient's color pulse (GPU in-place)
        if not footage:
            brightness_delta = cfg.color_pulse_amount * math.sin(progress * 2 * math.pi)
            saturation_mult = 1.0 + 0.05 * math.sin(progress * 2 * math.pi + math.pi / 2)
            kernels.compiled_apply_color_pulse(self.gpu.frame, brightness_delta, saturation_mult)
        elif not cfg.reverse_blur:
            kernels.compiled_apply_color_pulse(self.gpu.frame, -TEXT_DARKENING * look, 1.0)

        # 4. Vignette + noise (FUSED — one kernel launch instead of two)
        vignette_strength = look * (
            cfg.vignette_strength + cfg.vignette_pulse * math.sin(progress * 2 * math.pi)
        )
        noise_intensity = look * (
            cfg.noise_intensity if (cfg.enable_noise and cfg.noise_intensity > 0) else 0.0
        )
        noise_seed = frame_number * 12345 % 1000000 if noise_intensity > 0 else 0
        kernels.compiled_apply_vignette_and_noise(
            self.gpu.frame, vignette_strength, noise_intensity, noise_seed, cfg.width, cfg.height
        )

        # 5. Particles (GPU)
        self._render_particles(progress, cfg, look)
        if ordinary is not None:
            ordinary.back(self.gpu.frame, self.gpu.temp)

    def _fade_in(self, frame_number: int) -> float:
        """How much of the picture has come out of the fade colour, 0 to 1."""
        frames = int(0.8 * self.config.fps)
        if frame_number >= frames:
            return 1.0
        return 1.0 - (1.0 - frame_number / frames) ** 2

    def _fade_out(self, frame_number: int, progress: float) -> float:
        """How much of the fade colour covers the picture, 0 to 1."""
        if self.config.reverse_blur:
            return fading(progress)
        frames = int(1.5 * self.config.fps)
        start = self.total_frames - frames
        if frames <= 0 or frame_number < start:
            return 0.0
        return ((frame_number - start) / frames) ** 2

    def _load_background(self, cfg, t: float, progress: float) -> bool:
        """Fill the frame buffer for this frame; True when it came from footage.

        Three sources in order of preference: the slow-mo reader, a still
        background image, a generated gradient.
        """
        reader = cfg.background_reader
        if reader is not None:
            if self._sources_resident:
                # Keep interpolation on device; upload only sources entering
                # the four-frame window instead of a float frame every time.
                window = reader.next_blend()
                if window is not None:
                    self.gpu.blend_sources(*window)
                    return True
            else:
                bg_frame = reader.read_frame()
                if bg_frame is not None:
                    self.gpu.load_background(bg_frame)
                    return True

        if cfg.background_image is not None:
            self.gpu.load_still_background(cfg.background_image)
        else:
            self._render_gradient(t, progress, cfg)
        return False

    def _apply_animated_deblur(self, progress: float, cfg: KernelTitleConfig) -> None:
        """Apply animated blur transition (all GPU-resident).

        Intro (reverse_blur=False): full blur → sharp reveal in last 1s
        Ending (reverse_blur=True): sharp → full blur while it goes to the fade colour
        """
        blur_mix = _deblur_mix(progress, cfg)

        if blur_mix < 1.0:
            self.gpu.ensure_sharp()
            kernels.compiled_copy_field_3(self.gpu.frame, self.gpu.sharp)

        # A frame off the flat tail is blended with the sharp copy above, so it
        # needs its own blur however still the picture is holding.
        self._blur_for(cfg).apply(self.gpu.frame, reusable=blur_mix >= 1.0)

        if blur_mix < 1.0:
            kernels.compiled_blend_fields(self.gpu.frame, self.gpu.sharp, 1.0 - blur_mix)

    def _ordinary_light(self, cfg: KernelTitleConfig) -> OrdinaryLight | None:
        """The way to ordinary video's values and back, for a frame in an HDR film's own."""
        if cfg.film is None:
            return None
        if self._light is None:
            self._light = OrdinaryLight(cfg.film)
        return self._light

    def _blur_for(self, cfg: KernelTitleConfig) -> AnimatedBlur:
        """The blur for this frame's size and radius, rebuilt when either moves.

        A held blurred buffer is only the right picture for the radius and the
        frame size it was taken at, and both live on a mutable config.
        """
        key = (cfg.height, cfg.width, cfg.blur_radius)
        if self._animated_blur is None or self._animated_blur.key != key:
            self._animated_blur = AnimatedBlur(cfg.height, cfg.width, cfg.blur_radius)
        return self._animated_blur

    def _render_gradient(self, t: float, progress: float, cfg: KernelTitleConfig):
        """Render the background gradient directly to GPU frame buffer."""
        angle_rad = math.radians(cfg.gradient_angle)
        angle_offset = math.radians(cfg.gradient_rotation) * math.sin(progress * 2 * math.pi)
        current_angle = angle_rad + angle_offset

        if cfg.gradient_type == "aurora":
            if not hasattr(self, "_aurora_blobs"):
                self._init_aurora_blobs()
            kernels.compiled_generate_aurora_gradient(
                self.gpu.frame,
                self._aurora_blobs,
                len(self._aurora_blobs),
                cfg.width,
                cfg.height,
                t,
            )
        elif cfg.gradient_type == "radial":
            kernels.compiled_generate_radial_gradient(
                self.gpu.frame,
                self.color1[0],
                self.color1[1],
                self.color1[2],
                self.color2[0],
                self.color2[1],
                self.color2[2],
                0.7,
                cfg.width,
                cfg.height,
            )
        else:
            kernels.compiled_generate_linear_gradient(
                self.gpu.frame,
                self.color1[0],
                self.color1[1],
                self.color1[2],
                self.color2[0],
                self.color2[1],
                self.color2[2],
                current_angle,
                cfg.width,
                cfg.height,
            )

    def _init_aurora_blobs(self):
        """Initialize aurora gradient color blobs."""
        cfg = self.config
        rng = np.random.RandomState(42)

        if cfg.aurora_colors:
            colors = [hex_to_rgb(c) for c in cfg.aurora_colors]
        else:
            c1 = self.color1
            c2 = self.color2
            colors = [
                c1,
                c2,
                ((c1[0] + c2[0]) / 2, (c1[1] + c2[1]) / 2, (c1[2] + c2[2]) / 2),
                (min(1, c1[0] * 1.1), c1[1] * 0.9, c1[2] * 0.95),
                (c2[0] * 0.95, min(1, c2[1] * 1.05), c2[2] * 0.9),
            ]

        num_blobs = len(colors)
        blobs = np.zeros((num_blobs, 6), dtype=np.float32)

        for i, color in enumerate(colors):
            blobs[i, 0] = rng.uniform(cfg.width * 0.1, cfg.width * 0.9)
            blobs[i, 1] = rng.uniform(cfg.height * 0.1, cfg.height * 0.9)
            blobs[i, 2] = rng.uniform(cfg.width * 0.4, cfg.width * 0.8)
            blobs[i, 3] = color[0]
            blobs[i, 4] = color[1]
            blobs[i, 5] = color[2]

        self._aurora_blobs = blobs

    def _render_particles(self, progress: float, cfg: KernelTitleConfig, opacity: float = 1.0):
        """Render bokeh or fireworks particles (GPU-resident)."""
        if not cfg.enable_bokeh:
            return

        # WHY: particle position data (~500B for bokeh, ~10KB for fireworks) is
        # updated on CPU each frame. The implicit transfer is negligible vs
        # the ~13MB frame buffers that now stay on GPU.
        self.particles.update(progress)
        kernels.compiled_render_bokeh_particles(
            self.gpu.bokeh, self.particles.buffer, self.particles.count, cfg.width, cfg.height
        )
        # Each pixel reads only its own background, so the composite is safe in place.
        kernels.compiled_composite_rgba_over(
            self.gpu.frame, self.gpu.bokeh, self.gpu.frame, opacity
        )
