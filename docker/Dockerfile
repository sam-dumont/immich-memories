# Immich Memories - Docker Image
# Multi-stage build for smaller final image

# The web client (#1580): it is not committed, so the image builds it from web/. Every wheel of
# the app carries it (hatch_build.py refuses one without it).
# WHY: pinned to digest, like every base image here.
FROM node:26-slim@sha256:a74d637856659a6f5bb7e8e815a0c9c0be1901711ae0d0279c1e8a53e8d0c27e AS web-client
WORKDIR /build/web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

# Stage 1: Build dependencies
# WHY: pinned to digest to prevent supply-chain attacks via tag mutation
FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7 AS builder

# A failing command inside a pipe (the dependency pin filter below) fails the build.
SHELL ["/bin/bash", "-o", "pipefail", "-c"]

WORKDIR /app

# Install build dependencies
RUN --mount=type=bind,source=docker/apt-install.sh,target=/tmp/apt-install.sh \
    sh /tmp/apt-install.sh \
    build-essential \
    cmake \
    git \
    libopus-dev \
    pkg-config \
    && rm -rf /var/lib/apt/lists/*

# Layer order is for the build cache: everything up to the dependency wheels
# depends only on the lockfile, the build tooling and the build arguments that
# do not change per commit. The source tree and APP_VERSION (a new value on
# every commit) come after, so a code-only change rebuilds only the app wheels.
COPY docker/uv-requirements.txt ./docker/uv-requirements.txt
COPY docker/validate_install_extras.py ./docker/validate_install_extras.py
COPY pyproject.toml README.md uv.lock ./

ARG INSTALL_EXTRAS=all
ARG TARGETARCH

# WHY constraints from uv.lock (#345): a bare `pip wheel` re-resolves every
# dependency at build time, so the published image could ship a set CI never
# tested — that is how OpenCV 5 landed in a release (#339/#340). The lock is
# exported as a pip constraints file: the image resolves to exactly the
# versions the suite ran against.
RUN python docker/validate_install_extras.py "${INSTALL_EXTRAS}" >/dev/null && \
    if [ "${INSTALL_EXTRAS}" = "none" ]; then extras=""; else extras="--extra ${INSTALL_EXTRAS}"; fi && \
    pip install --no-cache-dir --require-hashes -r docker/uv-requirements.txt && \
    uv export --frozen --no-dev ${extras} --no-emit-project \
        --no-emit-package immich-memories-music --no-hashes \
        --format requirements-txt -o /constraints.txt
# pip rejects unnamed (path/editable) constraint lines; only pins may remain
RUN grep -E '^[A-Za-z0-9_.[-]+==' /constraints.txt > /constraints.pins && \
    mv /constraints.pins /constraints.txt

# WHY the CPU index: torch's CUDA dependencies are pinned on `sys_platform ==
# 'linux'` with no architecture guard, so PyPI hands aarch64 the same CUDA stack
# it hands x86_64 -- measured in this image at 3.3 GB of `nvidia`, 818 MB of
# triton and a 964 MB CUDA-flavoured torch, none of which a NAS or Pi-class box
# can use. Nothing in this image runs GPU inference: the model seats are ONNX
# Runtime on the CPU provider, and the only thing left that wants torch at all
# is local Demucs stem separation.
# Measured with INSTALL_EXTRAS=all on arm64: 7.08 GB -> 2.37 GB.
# `torchvision` is deliberately absent: nothing resolves it any more, now that
# the sensitive-content detector is an ONNX graph rather than a timm model. That
# retires the failure where a CPU-index torch met a PyPI torchvision, the C++
# operators never registered, and the detector died on import with `operator
# torchvision::nms does not exist` (#805, #806).
# TorchAudio is gone with Demucs 4.1, which reads and writes audio without it
# (#3099); its PyPI wheel used to drag in CUDA libraries on a CPU-only Torch (#1627).
# The wheels are built into their own directory, not /wheels, so a torch-free
# INSTALL_EXTRAS never installs them, and uv.lock is untouched so Apple
# development resolves exactly as before. The case list is what release.yml
# publishes; any other arch keeps the PyPI resolution rather than failing
# against an index that may not serve it.
RUN mkdir -p /torch-cpu && \
    case "${TARGETARCH}" in \
        amd64|arm64) \
            pip wheel --no-cache-dir --no-deps --wheel-dir=/torch-cpu \
                --index-url https://download.pytorch.org/whl/cpu \
                --constraint /constraints.txt torch ;; \
    esac

# The dependency wheels for INSTALL_EXTRAS, fetched from the lock alone so this
# layer survives a code-only commit. They go to /deps, not /wheels: the wheel
# step below still resolves the app exactly as before and only takes each file
# from here instead of the index. The torch family stays out: torch comes from
# /torch-cpu above, and the CUDA stack only follows PyPI's torch.
RUN python docker/validate_install_extras.py "${INSTALL_EXTRAS}" >/dev/null && \
    if [ "${INSTALL_EXTRAS}" = "none" ]; then extras=""; else extras="--extra ${INSTALL_EXTRAS}"; fi && \
    uv export --frozen --no-dev ${extras} --no-emit-project \
        --no-emit-package immich-memories-music --no-hashes \
        --format requirements-txt -o /deps.txt && \
    grep -E '^[A-Za-z0-9_.[-]+==' /deps.txt \
        | grep -vE '^(torch|torchaudio|triton|nvidia-[a-z0-9-]+|cuda-[a-z-]+)==' > /deps.pins && \
    pip wheel --no-cache-dir --no-deps --wheel-dir=/deps -r /deps.pins

COPY src/ ./src/
COPY hatch_build.py ./
COPY --from=web-client /build/src/immich_memories/web/client ./src/immich_memories/web/client
COPY packages/ ./packages/
COPY services/render-worker/ ./services/render-worker/

# hatch-vcs needs git history to detect version, which isn't available in Docker.
# The caller must provide the release identity explicitly.
ARG APP_VERSION
RUN if [ -z "${APP_VERSION}" ]; then echo "APP_VERSION build argument is required" >&2; exit 1; fi
ENV SETUPTOOLS_SCM_PRETEND_VERSION=${APP_VERSION}

# The bundled-music package is built from the tree so the image does not depend
# on it being published yet; pip then resolves the `music` extra against it.
RUN pip wheel --no-cache-dir --wheel-dir=/wheels --constraint /constraints.txt ./packages/immich-memories-music

RUN INSTALL_TARGET="$(python docker/validate_install_extras.py "${INSTALL_EXTRAS}")" && \
    pip wheel --no-cache-dir --wheel-dir=/wheels --find-links=/wheels --find-links=/deps --find-links=/torch-cpu --constraint /constraints.txt "${INSTALL_TARGET}"

# The worker uses the app and HTTP dependencies already built above.
RUN pip wheel --no-cache-dir --no-deps --wheel-dir=/wheels ./services/render-worker


# Stage 2: Runtime image
FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7

WORKDIR /app

# WHY the Vulkan manifest: on an NVIDIA card FFmpeg's libplacebo runs the
# render's tone mapping and transfer conversions through Vulkan (#2760). With the
# `graphics` capability the NVIDIA runtime mounts the driver and a manifest naming
# its GLX library, which cannot start Vulkan without an X server; this one names
# the EGL library, which can. The loader skips whichever fails, and both on a
# host without that driver.
COPY docker/nvidia_egl_icd.json /usr/share/vulkan/icd.d/nvidia_egl_icd.json

# The licence of the non-free iHD build installed below (amd64), copied from the
# exact Debian package so it ships on every architecture's image alike.
COPY docker/licenses/intel-media-driver-non-free.copyright /usr/share/licenses/intel-media-driver-non-free/copyright

# Install runtime dependencies.
# WHY the VA-API drivers: FFmpeg lists `vaapi` and `qsv` under -hwaccels because
# it is compiled with them, but libva needs a backend `*_drv_video.so` to talk to
# the GPU. The image shipped none, so `vaInitialize` failed with -542398533 on
# every Linux host and hardware encoding silently never happened. iHD covers Gen8+
# Intel including Gemini Lake and Quick Sync, i965 covers pre-Gen8 Intel, mesa
# covers AMD, and vainfo makes the next such failure diagnosable from inside the
# container. WHY iHD's non-free build: it carries Intel's prebuilt GPU kernels, which
# the main build leaves out for lack of source, and the encode paths that need them
# (AV1 on Arc is the one this image is after). It is MIT (Expat) like the main
# build, kernels included; its copyright file ships at
# /usr/share/licenses/intel-media-driver-non-free/copyright. Only that one package
# may come from non-free: the pin below gives every other non-free package -1.
# The other three are Debian main (MIT). `dpkg --print-architecture`
# rather than $TARGETARCH: the latter is empty under the legacy builder, which
# would silently ship the broken image again.
# WHY libmfx-gen1.2: the oneVPL GPU runtime. FFmpeg's QSV encoders go through the
# `libvpl2` dispatcher, which loads this runtime for Tiger Lake / Gen12 and newer Intel
# chips (Arc included); without it every QSV probe fails with MFX_ERR_NOT_FOUND and
# VAAPI encodes instead. WHY mesa-vulkan-drivers: Intel's (ANV) and AMD's (RADV) Vulkan
# drivers, so the title kernels and libplacebo's tone mapping can run on those GPUs;
# the image otherwise ships only NVIDIA's manifest. Both are probed before use, by a
# real encode and a pixel compare. lavapipe's manifest goes: it is Vulkan on the CPU,
# and slower there than the CPU paths it would displace.
# WHY libfribidi0: Pillow's wheels carry HarfBuzz but load FriBiDi from the
# system; without it an Arabic or Hebrew title is drawn unshaped (#1101).
# WHY postgresql-client: `store backup` / `store restore` run pg_dump and
# pg_restore when the store is on PostgreSQL (#871), and pg_dump reads servers up
# to its own major. Debian's is 17, so 19 comes from the PostgreSQL project's own
# repository; the key for it is in Debian's signed postgresql-common. Its dumps
# restore with 17 too, which older images carry. Raise it with each new major.
RUN --mount=type=bind,source=docker/apt-install.sh,target=/tmp/apt-install.sh \
    --mount=type=bind,source=docker/check-ffmpeg.sh,target=/tmp/check-ffmpeg.sh \
    sh /tmp/apt-install.sh \
    ffmpeg \
    libfribidi0 \
    libgl1 \
    libglib2.0-0 \
    libsm6 \
    libxext6 \
    libxrender1 \
    postgresql-common \
    && /usr/share/postgresql-common/pgdg/apt.postgresql.org.sh -y \
    && apt-get install -y --no-install-recommends postgresql-client-19 \
    && apt-get purge -y --auto-remove postgresql-common \
    && rm -f /etc/apt/sources.list.d/pgdg.* \
    && pg_dump --version \
    && sh /tmp/check-ffmpeg.sh \
    && if [ "$(dpkg --print-architecture)" = "amd64" ]; then \
         . /etc/os-release \
         && printf 'Types: deb\nURIs: http://deb.debian.org/debian\nSuites: %s %s-updates\nComponents: non-free\nSigned-By: /usr/share/keyrings/debian-archive-keyring.pgp\n' \
              "$VERSION_CODENAME" "$VERSION_CODENAME" > /etc/apt/sources.list.d/debian-non-free.sources \
         && printf 'Package: intel-media-va-driver-non-free intel-media-va-driver-non-free:amd64\nPin: release c=non-free\nPin-Priority: 500\n\nPackage: *\nPin: release c=non-free\nPin-Priority: -1\n' \
              > /etc/apt/preferences.d/non-free-intel-media-only \
         && apt-get update -o APT::Update::Error-Mode=any \
         && apt-get install -y --no-install-recommends \
           intel-media-va-driver-non-free \
           i965-va-driver \
           libmfx-gen1.2 \
           mesa-va-drivers \
           mesa-vulkan-drivers \
           vainfo \
         && rm -f /usr/share/vulkan/icd.d/lvp_icd.*.json; \
       fi \
    && rm -rf /var/lib/apt/lists/*

# WHY a mount and not COPY: COPY writes every wheel into a layer of its own, and the
# `rm -rf /wheels` that used to follow the install lands in a later layer, so it
# reclaimed nothing -- the image shipped each dependency twice, once compressed as a
# wheel and once unpacked into site-packages. A mount is never committed. Measured on
# arm64 with INSTALL_EXTRAS=all: 10.5 GB -> 7.08 GB, one fewer layer.
RUN --mount=type=bind,from=builder,source=/wheels,target=/wheels \
    pip install --no-cache-dir /wheels/*.whl && \
    pip uninstall -y pip wheel

# Import the real model loader: find_spec alone misses broken native libraries.
RUN python -c "import importlib.util; importlib.util.find_spec('demucs') and __import__('demucs.pretrained')"

# The Noto faces for every script the wheel does not carry (Arabic, Hebrew, the
# Indic scripts, Thai, CJK and more): 43 MB, 39.5 MB of it the two CJK
# collections. WHY at build time: a render never downloads a font. Each file is
# checked against its pinned SHA-256 in script_fonts.py and a mismatch fails the
# build. Outside $HOME because the config volume is mounted over it.
ENV IMMICH_MEMORIES_FONTS_DIR=/usr/share/immich-memories/fonts
RUN python -c "from immich_memories.titles.script_fonts import install_script_fonts; install_script_fonts()"

# The music-v5 library, unpacked at build time: a film never downloads music. The
# archive is checked against its pinned SHA-256 and a mismatch fails the build.
# Outside $HOME for the same reason as the fonts.
ENV IMMICH_MEMORIES_MUSIC_DIR=/usr/share/immich-memories/music-v5
RUN python -c "from immich_memories.music_library import install_music_v5; install_music_v5()"

# Create non-root user for security. UID/GID 1000 on purpose: it matches the first
# Linux user on most home servers (bind mounts of ./output and ./config are
# writable without chown) and the shipped Kubernetes/Terraform manifests
# (runAsUser: 1000).
RUN groupadd -g 1000 immich && useradd -u 1000 -g immich -d /home/immich -m immich

# Create config and cache directories with correct ownership
RUN mkdir -p /home/immich/.immich-memories/cache /app/output && \
    chown -R immich:immich /home/immich/.immich-memories /app/output

# Set environment variables
ENV PYTHONUNBUFFERED=1
ENV HOME=/home/immich
# Generated videos must land on the volume the compose quickstart mounts;
# the app default (~/Videos/Memories) would resolve inside the container.
ENV IMMICH_MEMORIES_OUTPUT__DIRECTORY=/app/output
# Detector models must land on the state volume too: the Hugging Face default
# (~/.cache) sits outside it, so every recreated container downloaded them again.
ENV IMMICH_MEMORIES_EDITORIAL__PREPARATION__DETECTOR_CACHE_DIR=/home/immich/.immich-memories/models/huggingface

# Switch to non-root user
USER immich

# Expose NiceGUI port
EXPOSE 8080

# Health check (use python instead of curl since slim image doesn't include curl).
# WHY 2 minutes to start: a first boot migrates the store before /health/live answers,
# which takes longer than 5 s on a small ARM box or a NAS.
HEALTHCHECK --interval=30s --timeout=10s --start-period=2m --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://localhost:8080/health/live', timeout=8)"]

# Default command: run the UI
CMD ["immich-memories", "ui", "--host", "0.0.0.0"]

# Last on purpose: every RUN after an ARG sees it, so a per-commit APP_VERSION
# declared at the top of this stage would rebuild the FFmpeg layer every time.
ARG APP_VERSION
ARG VCS_REF=unknown
ARG SOURCE_URL=https://github.com/sam-dumont/immich-memories

LABEL maintainer="Immich Memories Contributors"
LABEL description="Watch your memories again, in films you can make your own."
LABEL org.opencontainers.image.version="${APP_VERSION}" \
      org.opencontainers.image.revision="${VCS_REF}" \
      org.opencontainers.image.source="${SOURCE_URL}"
