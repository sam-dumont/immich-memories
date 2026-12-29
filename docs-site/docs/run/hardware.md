---
title: Hardware encoding
---

# Hardware encoding

Hardware encoding makes the final video faster. It does not select pictures or change the
preparation tier. Picture analysis can use a [separate inference service](../better/inference.md), local CUDA ONNX
or a Mac's MLX/Metal runtime.
Software encoding works when no usable encoder is found.

## Verify it

Start here:

```bash
immich-memories hardware
```

Docker:

```bash
docker compose exec immich-memories immich-memories hardware
```

The app runs a short test encode, not just a check that FFmpeg lists the codec. Each render logs one
line naming the encoder that made the film, its backend, the backend you asked for and the decode
backend, plus the reason when the film didn't go through the asked hardware:

```text
Phase Render: Encoded with h264_vaapi (backend vaapi, asked vaapi; decode vaapi) (0s)
Phase Render: Encoded with libx264 (backend software, asked vaapi; decode vaapi): h264_vaapi failed during the render (0s)
```

A scheduled run prints it in the container log; `immich-memories runs show` and the `report`
(`system.render_hardware`) keep it. Prepared facts do not need rebuilding after an encoder change.

With `advanced.hardware.gpu_decode` on (the default), the render also decodes H.264 and HEVC
clips on the hardware. On an NVIDIA card (CUDA) or a Mac (VideoToolbox), the clip then stays on
the GPU while it is scaled to the film's size, turned upright and given its blurred background,
and reaches the CPU once, at film size. HDR frames go to the hardware encoder as P010, the
format it reads, so nothing repacks them on the way. On a 4K test cut on an NVIDIA T1000 worker,
the render's CPU time dropped from 241 s to 72 s.

The picture stays within a few 10-bit code values of the CPU path. A clip the hardware fails to
decode is decoded again in software, and an FFmpeg without the GPU filters (checked once per run)
keeps the CPU path. Once per run, a short test clip of each codec is also decoded both ways. If
the hardware's frames don't match the software's, that codec decodes in software and the log says
so.

Tone mapping an HDR clip into an SDR film, and converting an SDR clip into an HDR one, also run on
the GPU when FFmpeg has libplacebo and a Vulkan device. The GPU runs the same maths as the CPU
chain (zscale and the `tonemap` filter), so the picture lands within a code value of it. A
one-frame comparison per run decides; anything that misses keeps the CPU. On the T1000 worker, 6 s
of 4K HLG tone-mapped to SDR went from 107 s of CPU to 3 s.

- **Docker and Kubernetes on NVIDIA:** the images' FFmpeg has libplacebo. The container needs the
  `graphics` driver capability for Vulkan, next to `video` for NVENC.
- **Mac:** Homebrew's `ffmpeg` has no libplacebo; `ffmpeg-full` does, through MoltenVK. It installs
  beside `ffmpeg` without replacing it, so put `$(brew --prefix ffmpeg-full)/bin` first on the
  `PATH` the app runs with. On an M-series Mac the same 6 s of 4K went from 17 s of CPU to 0.4 s.

Photo moves are cut on the GPU when title effects run on one (CUDA or Metal), and a Live Photo
burst is decoded on the GPU. On NVIDIA its merge is encoded with NVENC's lossless mode, which gives
back exactly the frames x264 would. The film then decodes the chosen moment straight from the merge,
with the same decoder as every other clip, instead of cutting it into a lossless x264 file first: on
an Intel iGPU that took about 26 s of CPU out of eight Live Photo cuts. Crossfades stay on the CPU: sending two 4K frames to the card
and one back costs more than the blend itself.

## Backends

| Hardware | Backend | Setup |
|---|---|---|
| Apple Silicon | VideoToolbox | Native Mac install; no device mapping |
| NVIDIA on Linux | NVENC | Driver, container toolkit and video capability |
| Intel integrated GPU | Quick Sync / VA-API | `/dev/dri` plus its render group |
| AMD on Linux | VA-API | `/dev/dri`, render group and Mesa driver |
| Rockchip RK3588 | rkmpp (H.264 only) | An FFmpeg built with rkmpp, `/dev/mpp_service` and `/dev/dri` |
| CPU | libx264 / libx265 | Always the fallback |

Normally leave probing on auto. To force a backend:

```yaml
advanced:
  hardware:
    backend: nvidia # auto, none, apple, vaapi, qsv or rkmpp also accepted
    encoder_preset: balanced
```

A pinned backend is the only one probed while it works. If it can't encode here, say Quick Sync
on an image without its runtime, the film still uses the GPU: the app falls back to the first
other backend that encodes (NVIDIA, then Apple, then Rockchip, then Quick Sync, then VA-API), logs it once, and
`preflight` shows a warning naming the pin and the backend in use. It drops to the CPU only when no
hardware backend works. `preflight`, `immich-memories hardware` and the run record all name the
backend the film actually uses.

Availability is per codec. The default `output.codec_policy: prefer_hardware` may choose a codec
the device can encode. `strict` honours the requested codec. Explicit HDR and ProRes do not get
that swap.

## Prerequisites

### NVIDIA

The card needs an NVENC unit (some entry cards, such as the GT 1030, have none) and Linux driver
**530.41.03 or newer**, for the FFmpeg in the app and CUDA images. With an older driver the log gives your
version and the one it needs, and the film is encoded on the CPU. The CUDA image's inference
wants a [newer one](../reference/inference-service.md#running-it-with-compose). A GTX 1070 (Pascal) and a
T1000 (Turing) both render with NVENC. H.264 is the default; HEVC needs a card that encodes it.

Install the NVIDIA driver and container toolkit. `nvidia-smi` working is not enough: NVENC needs
the **video** driver capability, and GPU tone mapping needs **graphics**. Add this to the app
service (merge with its existing `deploy:`):

```yaml
    environment:
      NVIDIA_DRIVER_CAPABILITIES: "compute,video,utility,graphics"
    deploy:
      resources:
        limits:
          memory: 4G
        reservations:
          devices:
            - driver: nvidia
              count: 1
              capabilities: [gpu, video, graphics]
```

Kubernetes's GPU overlay supplies the NVIDIA runtime and capabilities.
An incompatible driver/FFmpeg combination fails the probe and falls back to software.
The app image's CPU Torch build is intentional; use the CUDA inference service for GPU analysis.

### Apple Silicon

Use the versioned [native Apple Silicon installation](./uv-pip.md#apple-silicon). An existing
`all-mac` installation already includes the hardware bindings; there is no second app install.

VideoToolbox handles encoding and Metal handles title effects. The `mac` extra alone lacks the
classifiers needed for films. With `tier: auto`, Metal also selects GPU preparation (Full with an enabled reader). Set up the caption service and Laya, or choose `tier: basic` for CPU preparation. [Python installation](./uv-pip.md) also covers the FFmpeg build.

### Intel Quick Sync and AMD VAAPI

The amd64 image includes Intel and Mesa VA-API drivers, Intel's Quick Sync runtime
(`libmfx-gen1.2`) and Mesa's Vulkan drivers for Intel and AMD. Its Intel driver is Debian's
non-free iHD build: MIT like the main build, plus Intel's prebuilt GPU kernels, which the main
build leaves out. On a native Linux install, use `intel-media-va-driver-non-free` (or
`intel-media-va-driver`, without the kernels) or `mesa-va-drivers`, plus `libmfx-gen1.2` for
Quick Sync and `mesa-vulkan-drivers` for Vulkan.

On an Intel GPU from Tiger Lake on (Arc included), Quick Sync encodes the film. On older Intel
chips the app tries VA-API on the same chip, and the log says once why Quick Sync didn't start.
That fallback is not confirmed on Gemini Lake (J4125-class NAS chips): there both have failed and
the film was encoded in software, so plan for software encoding on those.

Before it picks an encoder, the app encodes two seconds of a test picture with it. If the encoder still
fails later on a photo, card, map or ending, that clip is encoded in software and the log says why.
Quick Sync takes the memory for its frames when it starts: about 0.1 GB at 1080p and 0.8 GB for 4K
HDR. An integrated GPU takes it from the machine's own memory, so count it in a container's limit.

With the Vulkan driver, title effects and HDR tone mapping run on the Intel or AMD GPU too, after the
same probes as on NVIDIA.

Pass the render device and its host numeric GID:

```bash
stat -c '%g' /dev/dri/renderD128
```

```yaml
services:
  immich-memories:
    devices:
      - /dev/dri:/dev/dri
    group_add:
      - "104" # use the GID printed above; DSM can use 937
```

The container's UID 1000 otherwise cannot open the device. Verify the driver too:

```bash
docker compose exec immich-memories vainfo
```

Look for `VAEntrypointEncSlice` or `VAEntrypointEncSliceLP`. ARM64 Docker has no bundled hardware
encoding path.

For VAAPI, `advanced.hardware.encoder_preset` maps `fast`, `balanced` and `quality` to
FFmpeg compression levels 7, 4 and 1. Lower levels favor quality; higher levels favor speed.
Supported levels depend on the driver. Changing the preset can change pixels and file size,
even at the same QP, and will not necessarily speed up a film dominated by CPU filters.

## NAS output and HDR

Basic output is capped at 1080p, in the film's orientation. A J4125-class NAS can encode H.264 but
not HEVC. With the default hardware preference, auto HDR can become an SDR H.264 film instead
of forcing slow software HEVC. Strict codec policy or explicit HDR can require software.

## Quality: one dial, calibrated per encoder

| `output.quality` | Use it for |
|---|---|
| `balanced` (default) | Normal films |
| `high` | More detail, larger files |
| `fast` | Balanced picture quality with a faster encoder preset |

Hardware encoders trade speed for larger files at similar picture quality. Exact CRF/QP values,
SSIM measurements and bitrate comparisons are in [Encoder calibration](./reference/rendering.md#quality-one-dial-calibrated-per-encoder).

## Without a GPU

The CPU still prepares, selects and renders films. HEVC is the slow part, and an HDR film needs it: x265 encodes one frame at a time here, which costs some speed. For a faster film on a CPU, keep the default, H.264. Preflight reports `Software encoding (libx264)` as OK when no GPU is available. Titles use a static background and text drawn once by Pillow; FFmpeg slides, scales and fades the text. Hardware encoding can still encode those title frames. Moving gradients, bokeh and animated deblur need a rendering GPU. [Measured](../better/measured.md) separates picture analysis from rendering costs.

## Title kernels

`preflight` names the title renderer: GPU kernels, or Pillow text animated by FFmpeg on the CPU. `IMMICH_FORCE_CPU=1` selects the CPU path for title videos.
[Renderer backends and memory budgets](./reference/rendering.md) have the technical details.

### CPUs without AVX

Older Celerons and Atoms can lack AVX. The app tests the kernel renderer in a child process, then
uses Pillow raster text animated by FFmpeg if the probe cannot start. Preflight reports this supported path as OK: `CPU titles (Pillow + FFmpeg); moving backgrounds need a GPU`. Font, layout, palette, duration and frame rate remain; moving gradients and kernel effects do not.

## What the card is actually worth

Measure a small film first. Downloads, title rendering and final playback checks can dominate even
with a fast encoder. The [measurements](../better/measured.md) show where time is spent.
