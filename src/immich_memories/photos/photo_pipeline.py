"""Render one photograph as an animated video clip.

Streams frames directly to FFmpeg via stdin pipe — never holds more than
one frame in memory at a time.
"""

from __future__ import annotations

import logging
import subprocess
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any

import cv2
import httpx
import numpy as np

from immich_memories.analysis.facts.framing_target import picture_faces
from immich_memories.analysis.facts.subject_framing import FaceBox
from immich_memories.api.immich import ImmichAPIError
from immich_memories.api.models import Asset
from immich_memories.config.models.render import PhotoConfig
from immich_memories.generate_privacy import clip_location_name
from immich_memories.photos.animator import prepare_photo_source
from immich_memories.photos.encoding import photo_encoding_plan
from immich_memories.photos.ken_burns_moves import film_subject
from immich_memories.photos.light_background import light_background
from immich_memories.photos.photo_looks import LIGHT, FramedStill, framed_still, prepared_box
from immich_memories.photos.renderer import (
    KenBurnsLayers,
    KenBurnsParams,
    ken_burns_layers,
    move_frames,
)
from immich_memories.photos.still_place import StillPlace
from immich_memories.processing.assembly_config import AssemblyClip
from immich_memories.processing.clip_encoder import encoder_args_for_plan
from immich_memories.processing.encoding_plan import EncodingPlan, HdrTransfer
from immich_memories.processing.ffmpeg_runner import write_frames_to_ffmpeg
from immich_memories.processing.ffmpeg_threads import with_cpu_threads
from immich_memories.processing.hardware_encode import EncodeFailed, apply_hardware_encode
from immich_memories.processing.software_fallback import encoding_in_software_on_failure

if TYPE_CHECKING:
    from immich_memories.config.loader import Config
    from immich_memories.processing.hardware import HWAccelCapabilities

logger = logging.getLogger(__name__)

# Reference white, in nits.
SDR_WHITE_NITS = 203


# How many previews the tie-break may fetch when nothing cached them. The
# photos in contention are what it is for, and a library's worth of previews
# is the cost the LLM shortlist exists to avoid.
# Scoring one photo costs an LLM round trip, so the shortlist is what actually
# determines how long a run takes. A real library produced a 1194-photo
# shortlist to place a few dozen photos, which ran for hours.
# Undated photos sort first rather than dropping out of the grouping.
# What counts as one moment when sampling photos for a content look.
# How much of a photo's score the pixels are allowed to decide. The metadata
# terms keep their meaning, but they no longer decide the whole ordering on
# their own.
def source_photo_path(asset: Asset, work_dir: Path) -> Path:
    ext = Path(asset.original_file_name).suffix if asset.original_file_name else ".jpg"
    return work_dir / f"{asset.id}{ext}"


def _prepared_photo_pixels(
    raw_path: Path, box: tuple[int, int], work_dir: Path, gain_map: bool = True
):
    """Decode the source into integer RGB (16-bit for gain-mapped HDR), or report it unreadable."""
    # Prepare (HEIC decode, gain map extraction for HDR).
    # WHY a 1.5x box (#423, `photo_looks.prepared_box`): the renderer samples at
    # most output x 1.5 max zoom, and it holds three copies of whatever it is
    # given. Measured on a 24.5 MP HEIC at 4K: 2.0x paid 0.63 s and 0.32 GB per
    # photo for pixels its own resize discarded.
    prepared = prepare_photo_source(raw_path, work_dir, max_size=box, gain_map=gain_map)

    if prepared.pixels is not None:
        return prepared, prepared.pixels
    # Load image — 16-bit for gain-mapped HDR, 8-bit for SDR
    img = cv2.imread(str(prepared.path), cv2.IMREAD_UNCHANGED)
    if img is None:
        logger.warning(f"Failed to read {prepared.path}")
        return None
    return prepared, cv2.cvtColor(img, cv2.COLOR_BGR2RGB)


def photo_rendition(asset: Asset) -> str:
    """Which of Immich's files a still is rendered from: its edit when it has one (#2114)."""
    return "edited" if asset.is_edited else "original"


def download_photo(download_fn: Any, asset: Asset, raw_path: Path) -> None:
    """Download from Immich, asking for Immich's own edited render (crop, rotate,
    mirror) when the asset carries one -- never the untouched original (#2114)."""
    if photo_rendition(asset) == "edited":
        download_fn(asset.id, raw_path, edited=True)
    else:
        download_fn(asset.id, raw_path)


def render_single_photo(
    asset: Asset,
    config: PhotoConfig,
    target_w: int,
    target_h: int,
    work_dir: Path,
    download_fn: Any,
    fps: int = 30,
    *,
    source_path: Path | None = None,
    encoding_plan: EncodingPlan | None = None,
    encoding_config: Config | None = None,
    capabilities: HWAccelCapabilities | None = None,
    output_format: str | None = None,
    scale_mode: str = "blur",
    subjects: Collection[str | None] = (),
    presence: Mapping[str, float] | None = None,
    opening: tuple[float, float, float, float] | None = None,
    film_transfer: HdrTransfer | None = None,
    fills_cell: bool = False,
) -> AssemblyClip | None:
    """Download, prepare, render (streaming), and encode a single photo.

    `scale_mode` is the look on a canvas of another shape (`photo_looks`): "blur", "fit",
    a "crop" filling the canvas around the faces, or "auto" (a crop only with faces).
    `subjects` (names or person ids) are whom the move ends on, and `presence` the part of the
    film each person is in, which a filled crop weighs its faces by; `opening` is what the film
    goes through into its next photo, and what that crop is for with nobody there; `film_transfer`,
    when known, is the HDR film's, made in it. A still that `fills_cell` is a shared slot's cell
    (#2468).
    """
    try:
        raw_path = source_photo_path(asset, work_dir) if source_path is None else source_path
        if source_path is None and not raw_path.exists():
            download_photo(download_fn, asset, raw_path)
        framed = _framed_source(
            asset, raw_path, work_dir, (target_w, target_h), scale_mode, subjects, presence,
            opening=opening, fps=fps, duration=config.duration, fills_cell=fills_cell,
            gain_map=_film_shows_gain_maps(
                encoding_plan, encoding_config, capabilities, output_format, film_transfer
            ),
        )  # fmt: skip
        if framed is None:
            return None
        prepared, still = framed

        # Stream-render to mp4 (O(1) memory — one frame at a time)
        output_path = work_dir / f"{asset.id}_photo.mp4"
        # WHY: peak_nits = headroom * 203 — varies per photo, baked into
        # the 16-bit normalization. zscale npl must match.
        peak_nits = (
            getattr(prepared, "peak_nits", 1000) if prepared.has_gain_map else SDR_WHITE_NITS
        )
        _stream_render_to_mp4(
            still.pixels,
            still.params,
            output_path,
            target_w,
            target_h,
            gain_map_hdr=prepared.has_gain_map,
            peak_nits=peak_nits,
            primaries=getattr(prepared, "primaries", "bt709"),
            encoding_plan=encoding_plan,
            encoding_config=encoding_config,
            capabilities=capabilities,
            output_format=output_format,
            scale_mode=still.fill,
            film_transfer=film_transfer,
        )
        if not output_path.exists() or output_path.stat().st_size < 100:
            logger.warning(f"Encoding failed for {asset.id}")
            return None

        return AssemblyClip(
            path=output_path,
            duration=config.duration,
            date=asset.local_taken_at.isoformat() if asset.file_created_at else None,
            asset_id=asset.id,
            is_photo=True,
            gain_map_hdr=prepared.has_gain_map,
            latitude=asset.exif_info.latitude if asset.exif_info else None,
            longitude=asset.exif_info.longitude if asset.exif_info else None,
            location_name=clip_location_name(asset.exif_info),
            place=StillPlace.of(still, (target_w, target_h)),
        )
    except (ImmichAPIError, httpx.HTTPError, OSError, subprocess.SubprocessError, ValueError) as e:
        # A download streams, so Immich's 404 for it arrives as httpx's own error.
        logger.warning(f"Failed to render photo {asset.id}: {e}")
        return None


def _framed_source(
    asset: Asset,
    raw_path: Path,
    work_dir: Path,
    canvas: tuple[int, int],
    look: str,
    subjects: Collection[str | None],
    presence: Mapping[str, float] | None,
    *,
    fps: int,
    duration: float,
    fills_cell: bool = False,
    opening: tuple[float, float, float, float] | None = None,
    gain_map: bool = True,
) -> tuple[Any, FramedStill] | None:
    """The prepared source and the still as the look shows it, or None when unreadable."""
    faces = picture_faces(asset, subjects, presence)
    if opening is not None:
        faces = replace(faces, opening=FaceBox(*opening, named=False))
    box = prepared_box(look, canvas, has_faces=bool(faces.faces))
    loaded = _prepared_photo_pixels(raw_path, box, work_dir, gain_map)
    if loaded is None:
        return None
    prepared, img = loaded
    # The prepared pixels are upright (EXIF applied), so their shape is the picture's own.
    still = framed_still(
        asset.id,
        img,
        faces,
        film_subject(subjects),
        canvas,
        look,
        fps=fps,
        duration=duration,
        fills_cell=fills_cell,
    )
    return prepared, still


# sRGB and BT.709 SDR share their range and near enough their curve: only the
# matrix changes, and the tags say so to every later decoder.
_SDR_CHAIN = (
    "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p"
    ",setparams=range=tv:color_primaries=bt709:color_trc=bt709:colorspace=bt709"
)


_TRC_NAME = {
    HdrTransfer.PQ: "smpte2084",
    HdrTransfer.HLG: "arib-std-b67",
}


def photo_filter_chain(
    *,
    gain_map_hdr: bool,
    has_zscale: bool,
    peak_nits: int,
    primaries: str,
    hdr_film: bool = True,
) -> tuple[str, str]:
    """The pipe format and filter chain for one photo clip.

    A gain-mapped source arrives as 16-bit linear at its own peak and leaves as
    PQ. An 8-bit sRGB source leaves as PQ at 203 nits for an HDR clip, and as
    BT.709 SDR otherwise.

    WHY r=tv: left out, zscale picks the range itself. FFmpeg 7 and later write limited,
    FFmpeg 6.1 (Ubuntu 24.04's) full, and every step after this
    reads limited: photos came out brighter and more contrasted.
    """
    if not gain_map_hdr and not hdr_film:
        # WHY (#2344): a source that was never HDR must not pass through PQ and
        # back. The tone map on the way down dimmed white 235 to 184 and lifted
        # the blacks.
        return "rgb24", _SDR_CHAIN
    if not has_zscale:
        # WHY: without zscale neither transfer conversion is possible. Render
        # plain SDR rather than tagging untransformed pixels as HDR.
        logger.warning("zscale not available — rendering photo as SDR")
        return "rgb24", _SDR_CHAIN
    if gain_map_hdr:
        return "rgb48le", (
            f"zscale=t=smpte2084:tin=linear"
            f":p=bt2020:pin={primaries}"
            f":m=bt2020nc:min=bt709"
            f":npl={peak_nits}:r=tv"
            f",format=yuv420p10le"
        )
    # A photograph with no gain map still gets PQ, at SDR reference white.
    return "rgb24", (
        "zscale=t=smpte2084:tin=iec61966-2-1"
        ":p=bt2020:pin=bt709"
        ":m=bt2020nc:min=bt709"
        ":npl=203:r=tv"
        ",format=yuv420p10le"
    )


def _at_pipe_depth(img: np.ndarray, *, sixteen_bit: bool) -> np.ndarray:
    """The source at the pipe's integer depth, so the renderer works in it directly.

    WHY (#1527): the renderer used to receive float32, 12 bytes a pixel, and every
    frame was scaled, clipped and cast back to integers: at 4K that held the source,
    its resized copy and its blur as floats, plus four frame-sized copies. OpenCV
    resizes, blurs and warps 8- and 16-bit images natively and rounds as it goes.
    8 to 16 bits is exact (x257); 16 to 8 bits truncates as the float path did.
    """
    if sixteen_bit and img.dtype == np.uint8:
        return img.astype(np.uint16) * 257
    if not sixteen_bit and img.dtype == np.uint16:
        return (img.astype(np.uint32) * 255 // 65535).astype(np.uint8)
    return img


def film_rgb_filters(plan: EncodingPlan, *, hdr: bool) -> tuple[str, str, str]:
    """The RGB pipe format, conversion into it and encoder filter for film-colour frames."""
    if hdr:
        matrix, fmt = "bt2020", "rgb48le"
        frame_vf = (
            "scale=in_range=full:out_color_matrix=bt2020:out_range=tv,format=yuv420p10le"
            f",setparams=range=tv:color_primaries=bt2020:color_trc={_TRC_NAME[plan.target_transfer]}"
            ":colorspace=bt2020nc"
        )
    else:
        matrix, fmt = "bt709", "rgb24"
        frame_vf = _SDR_CHAIN
    to_rgb = (
        f"scale=in_color_matrix={matrix}:in_range=tv:out_range=full"
        f":flags=accurate_rnd+full_chroma_int,format={fmt}"
    )
    return fmt, to_rgb, frame_vf


def _convert_still_once(
    source: np.ndarray, pix_fmt: str, vf: str, *, hdr: bool, plan: EncodingPlan
) -> tuple[np.ndarray, str, str]:
    """Run the still's colour chain once; return the converted pixels and the per-frame chain.

    The chain that used to run on every frame runs on the picture, and its result comes
    back as RGB in the film's own transfer (16-bit for HDR, 8-bit for SDR). Each frame
    then needs only the matrix and range conversion to the encoder's planar format.
    """
    rows, columns = source.shape[:2]
    # WHY (#2708): the chain passes through 4:2:0, whose chroma covers two pixels a side,
    # so zscale refuses an odd side. The picture is rounded up to that grid with a copy of
    # its edge, as the film's encode rounds its own frame, and cropped back afterwards.
    source = np.pad(source, ((0, rows % 2), (0, columns % 2), (0, 0)), mode="edge")
    height, width = source.shape[:2]
    out_fmt, to_rgb, frame_vf = film_rgb_filters(plan, hdr=hdr)
    result = subprocess.run(  # noqa: S603
        with_cpu_threads(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "rawvideo",
                "-pix_fmt",
                pix_fmt,
                "-s",
                f"{width}x{height}",
                "-i",
                "pipe:0",
                "-vf",
                f"{vf.lstrip(',')},{to_rgb}",
                "-frames:v",
                "1",
                "-f",
                "rawvideo",
                "pipe:1",
            ]
        ),  # fmt: skip
        # Bytes, not elements: subprocess slices a memoryview by its own item size.
        input=np.ascontiguousarray(source).data.cast("B"),
        capture_output=True,
        timeout=300,
        check=False,
    )
    dtype = np.uint16 if out_fmt == "rgb48le" else np.uint8
    expected = width * height * 3 * np.dtype(dtype).itemsize
    if result.returncode or len(result.stdout) != expected:
        raise RuntimeError(
            f"Photo colour conversion failed: {result.stderr.decode(errors='replace')[-1500:]}"
        )
    converted = np.frombuffer(result.stdout, dtype=dtype).reshape(height, width, 3)
    return np.ascontiguousarray(converted[:rows, :columns]), out_fmt, frame_vf


def _sdr_still_in_hdr_chain(target: HdrTransfer) -> str:
    """An SDR still converted to an HDR film's transfer as the assembly converts SDR clips.

    The film used to receive SDR stills as BT.709 clips and convert every frame with
    this same zscale, reading the pixels as BT.709 at 203 nits.
    """
    from immich_memories.processing.hdr_utilities import get_hdr_conversion_filter

    return "scale=out_color_matrix=bt709:out_range=tv,format=yuv444p16le" + (
        get_hdr_conversion_filter("sdr", target.value, source_primaries="bt709", required=True)
    )


def _pq_still_in_hlg_chain() -> str:
    """A PQ still converted to HLG as the assembly converts a PQ clip."""
    from immich_memories.processing.hdr_utilities import get_hdr_conversion_filter

    return "scale=in_range=full:out_color_matrix=bt2020:out_range=tv,format=yuv444p16le" + (
        get_hdr_conversion_filter("pq", "hlg", required=True)
    )


@dataclass(frozen=True)
class _StillColor:
    """How one still reaches its encoder's colour."""

    plan: EncodingPlan
    pix_fmt: str
    # Run on the picture once when ``convert_source``, else on every frame.
    vf: str
    convert_source: bool
    # Run once on the resampled picture and its blur, before any frame is cut.
    recolor: str | None = None


def _film_shows_gain_maps(
    encoding_plan: EncodingPlan | None,
    encoding_config: Config | None,
    capabilities: HWAccelCapabilities | None,
    output_format: str | None,
    film_transfer: HdrTransfer | None,
) -> bool:
    """Whether a gain-mapped photo stays HDR here: asked before decoding, which then either
    applies the gain map or takes the standard picture beside it."""
    from immich_memories.processing.hdr_utilities import check_zscale_available

    if not check_zscale_available():
        return False
    plan = encoding_plan or photo_encoding_plan(
        encoding_config,
        transfer=HdrTransfer.PQ if film_transfer is None else film_transfer,
        capabilities=capabilities,
        format_override=output_format,
    )
    return plan.hdr


def _still_color(
    *,
    gain_map_hdr: bool,
    peak_nits: int,
    primaries: str,
    encoding_plan: EncodingPlan | None,
    encoding_config: Config | None,
    capabilities: HWAccelCapabilities | None,
    output_format: str | None,
    film_transfer: HdrTransfer | None,
) -> _StillColor:
    """The still's plan and colour chains, in the film's transfer when it is known."""
    from immich_memories.processing.hdr_utilities import (
        check_zscale_available,
        get_hdr_conversion_filter,
    )

    has_zscale = check_zscale_available()
    own = HdrTransfer.PQ if has_zscale and gain_map_hdr else HdrTransfer.NONE
    # Source HDR is known only after decoding its gain map. Filter availability
    # cannot tell us whether the photograph or the requested film needs HDR.
    plan = encoding_plan or photo_encoding_plan(
        encoding_config,
        transfer=film_transfer if has_zscale and film_transfer is not None else own,
        capabilities=capabilities,
        format_override=output_format,
    )
    in_film = film_transfer is not None and plan.hdr and plan.target_transfer is film_transfer
    pix_fmt, vf = photo_filter_chain(
        gain_map_hdr=gain_map_hdr,
        has_zscale=has_zscale,
        peak_nits=peak_nits,
        primaries=primaries,
        hdr_film=plan.hdr and (gain_map_hdr or not in_film),
    )
    if in_film and not gain_map_hdr:
        return _StillColor(plan, pix_fmt, vf, False, _sdr_still_in_hdr_chain(plan.target_transfer))
    if in_film and plan.target_transfer is HdrTransfer.HLG:
        return _StillColor(plan, pix_fmt, vf, True, _pq_still_in_hlg_chain())
    convert = has_zscale and plan.hdr
    if convert:
        vf += get_hdr_conversion_filter("pq", plan.target_transfer.value, required=True)
    return _StillColor(plan, pix_fmt, vf, convert)


def _recolored(layers: KenBurnsLayers, color: _StillColor) -> tuple[KenBurnsLayers, str, str]:
    """The layers in the film's transfer, with the frame format and chain they now need."""
    assert color.recolor is not None  # noqa: S101
    chain = color.recolor
    frame: list[str] = []

    def convert(image: np.ndarray) -> np.ndarray:
        fmt = "rgb48le" if image.dtype == np.uint16 else "rgb24"
        converted, out_fmt, frame_vf = _convert_still_once(
            image, fmt, chain, hdr=True, plan=color.plan
        )
        frame[:] = [out_fmt, frame_vf]
        return converted

    recolored = layers.recolored(convert)
    return recolored, frame[0], frame[1]


def _frame_source(
    img: np.ndarray,
    color: _StillColor,
    params: KenBurnsParams,
    size: tuple[int, int],
    scale_mode: str,
    peak_nits: int = SDR_WHITE_NITS,
) -> tuple[KenBurnsLayers, str, str]:
    """What the frames are cut from, and the pipe format and chain they reach FFmpeg with.

    Raises RuntimeError only when the still was to be rendered in the film's transfer.
    """
    pix_fmt, vf = color.pix_fmt, color.vf
    source = _at_pipe_depth(img, sixteen_bit=pix_fmt == "rgb48le")
    backdrop = None
    if scale_mode == LIGHT:
        white = SDR_WHITE_NITS / peak_nits if pix_fmt == "rgb48le" else None
        backdrop = light_background(source, size, linear_white=white)
    if color.convert_source:
        # WHY (#2687): the colour of a still never changes, so its transfer conversion
        # runs once on the picture, not
        # once on each of the 100+ frames cut from it. The frames then only move.
        try:
            if backdrop is not None:
                backdrop, _, _ = _convert_still_once(
                    backdrop, pix_fmt, vf, hdr=color.plan.hdr, plan=color.plan
                )
            source, pix_fmt, vf = _convert_still_once(
                source, pix_fmt, vf, hdr=color.plan.hdr, plan=color.plan
            )
        except RuntimeError as exc:
            if color.recolor is not None:
                raise
            # An FFmpeg whose filter probe said yes but cannot run the chain on a still:
            # keep the per-frame chain, which is what every earlier release did.
            logger.warning("Converting the still once failed; converting per frame: %s", exc)
    layers = ken_burns_layers(source, *size, params, scale_mode=scale_mode)
    if layers.letterboxed:
        layers = replace(layers, backdrop=backdrop)
    if color.recolor is None:
        return layers, pix_fmt, vf
    # WHY (#2709): the film converted this still to its own transfer on every frame.
    # The move still resamples and blurs in the still's own transfer, as it did, and
    # only the picture it moves over is converted, once.
    return _recolored(layers, color)


def _stream_render_to_mp4(
    img: np.ndarray,
    params: KenBurnsParams,
    output_path: Path,
    target_w: int,
    target_h: int,
    gain_map_hdr: bool = False,
    peak_nits: int = 203,
    primaries: str = "bt709",
    encoding_plan: EncodingPlan | None = None,
    encoding_config: Config | None = None,
    capabilities: HWAccelCapabilities | None = None,
    output_format: str | None = None,
    scale_mode: str = "blur",
    film_transfer: HdrTransfer | None = None,
) -> None:
    """Render Ken Burns frames and stream directly to FFmpeg.

    Preserves HDR in HEVC only for a gain-mapped source in an HDR film.

    For gain-mapped HDR sources (16-bit linear from Apple gain map),
    pipes rgb48le and uses zscale tin=linear. For SDR sources (8-bit sRGB),
    pipes rgb24 and uses zscale tin=iec61966-2-1.

    Streams one frame at a time — O(1) memory.
    """
    color = _still_color(
        gain_map_hdr=gain_map_hdr,
        peak_nits=peak_nits,
        primaries=primaries,
        encoding_plan=encoding_plan,
        encoding_config=encoding_config,
        capabilities=capabilities,
        output_format=output_format,
        film_transfer=film_transfer,
    )
    plan = color.plan
    try:
        layers, pix_fmt, vf = _frame_source(
            img, color, params, (target_w, target_h), scale_mode, peak_nits
        )
    except RuntimeError as exc:
        # The film converts a still it cannot take in its own transfer, as it always did.
        logger.warning("Converting the still to the film's transfer failed: %s", exc)
        _stream_render_to_mp4(
            img, params, output_path, target_w, target_h, gain_map_hdr, peak_nits,
            primaries, encoding_plan, encoding_config, capabilities, output_format,
            scale_mode,
        )  # fmt: skip
        return

    encode_rgb_frames(
        partial(move_frames, layers, params),
        output_path,
        plan,
        pix_fmt=pix_fmt,
        vf=vf,
        size=(target_w, target_h),
        fps=params.fps,
        seconds=params.duration,
    )


def encode_rgb_frames(
    frames: Callable[[], Iterable[np.ndarray]],
    output_path: Path,
    plan: EncodingPlan,
    *,
    pix_fmt: str,
    vf: str,
    size: tuple[int, int],
    fps: int,
    seconds: float,
    exact: bool = False,
    sound: AssemblyClip | None = None,
) -> None:
    """Encode RGB frames with silence or a shot's own sound, one in memory at a time.

    `frames` draws them from the first one, again when the hardware encoder fails halfway.
    `exact` says the frames last `seconds` to the frame, so nothing has to end the other early.
    FFmpeg's way to do that holds back seconds of frames: 0.8 GB more for 12 of them in 4K HDR.
    """

    audio = ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
    if sound is not None:
        audio = [
            "-ss", str(sound.input_seek), "-t", str(seconds), "-i", str(sound.path),
            "-map", "0:v:0", "-map", "1:a:0", "-af", "aresample=async=1:first_pts=0,apad",
        ]  # fmt: skip

    def _buffers() -> Iterator[memoryview]:
        for frame in frames():
            # Each frame is a C-contiguous array nobody writes to while FFmpeg reads it,
            # so it goes out in place instead of from a copy.
            yield frame.data

    def _encode(used: EncodingPlan) -> None:
        returncode, stderr_text = write_frames_to_ffmpeg(
            with_cpu_threads(
                apply_hardware_encode(
                    [
                        "ffmpeg",
                        "-y",
                        "-f",
                        "rawvideo",
                        "-pix_fmt",
                        pix_fmt,
                        "-s",
                        f"{size[0]}x{size[1]}",
                        "-r",
                        str(fps),
                        "-i",
                        "pipe:0",
                        *audio,
                        "-vf",
                        vf,
                        *encoder_args_for_plan(used, frame_size=size),
                        "-c:a",
                        "aac",
                        "-b:a",
                        "128k",
                        "-t",
                        str(seconds),
                        *([] if exact else ["-shortest"]),
                        str(output_path),
                    ],
                    pixel_format=used.pixel_format,
                )
            ),
            _buffers(),
        )

        if returncode != 0:
            raise EncodeFailed(f"Photo FFmpeg encoding failed (exit {returncode}): {stderr_text}")

    encoding_in_software_on_failure(plan, _encode)


@dataclass(frozen=True)
class FilmStill:
    """A whole picture in the film's own colour, upright, and how frames of it are encoded."""

    pixels: np.ndarray
    plan: EncodingPlan
    pix_fmt: str
    vf: str


def film_still(
    raw_path: Path,
    box: tuple[int, int],
    work_dir: Path,
    *,
    film_transfer: HdrTransfer,
    encoding_config: Config | None = None,
    capabilities: HWAccelCapabilities | None = None,
    output_format: str | None = None,
) -> FilmStill | None:
    """The picture decoded to fit ``box`` and converted once, so that pictures of every kind can
    share a frame. None or OSError when it can't be read, RuntimeError when it can't be
    converted."""
    gain_map = _film_shows_gain_maps(
        None, encoding_config, capabilities, output_format, film_transfer
    )
    loaded = _prepared_photo_pixels(raw_path, box, work_dir, gain_map)
    if loaded is None:
        return None
    prepared, img = loaded
    color = _still_color(
        gain_map_hdr=prepared.has_gain_map,
        peak_nits=prepared.peak_nits if prepared.has_gain_map else 203,
        primaries=prepared.primaries,
        encoding_plan=None,
        encoding_config=encoding_config,
        capabilities=capabilities,
        output_format=output_format,
        film_transfer=film_transfer,
    )
    pix_fmt, vf = color.pix_fmt, color.vf
    pixels = _at_pipe_depth(img, sixteen_bit=pix_fmt == "rgb48le")
    if color.convert_source:
        pixels, pix_fmt, vf = _convert_still_once(
            pixels, pix_fmt, vf, hdr=color.plan.hdr, plan=color.plan
        )
    if color.recolor is not None:
        pixels, pix_fmt, vf = _convert_still_once(
            pixels, pix_fmt, color.recolor, hdr=True, plan=color.plan
        )
    return FilmStill(pixels, color.plan, pix_fmt, vf)
