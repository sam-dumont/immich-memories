"""What the inference images and their compose wiring must keep doing.

Both variants come out of one Dockerfile, and the traps they have to avoid are
build-time ones a unit test is the only cheap guard against: a CUDA wheel in the
cpu image, overlapping CPU/GPU runtime packages, and a writable cache mount hiding the bundled model weights.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
DOCKERFILE = REPO_ROOT / "docker" / "Dockerfile.inference"
HWACCEL = REPO_ROOT / "docker" / "hwaccel.inference.yml"
COMPOSE = REPO_ROOT / "docker-compose.yml"
GPU_COMPOSE = REPO_ROOT / "docker-compose.gpu.yml"
CUDA_COMPOSE = REPO_ROOT / "docker-compose.cuda.yml"
SERVICE = "immich-memories-inference"
PORT = "8092"


def instructions(source: str) -> list[str]:
    """Logical Dockerfile lines: continuations joined, comments dropped."""
    joined = re.sub(r"\\\s*\n\s*", " ", source)
    return [
        re.sub(r"[ \t]+", " ", line).strip()
        for line in joined.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]


def stage(name: str) -> list[str]:
    """The instructions of one build stage, in file order."""
    lines = instructions(DOCKERFILE.read_text())
    starts = [index for index, line in enumerate(lines) if re.match(rf"FROM .+ AS {name}$", line)]
    assert starts, f"no stage named {name}"
    following = [
        index for index in range(starts[0] + 1, len(lines)) if lines[index].startswith("FROM ")
    ]
    return lines[starts[0] : following[0] if following else len(lines)]


def compose_service() -> dict:
    return yaml.safe_load(GPU_COMPOSE.read_text())["services"][SERVICE]


def compose_image(service: str) -> str:
    source = COMPOSE if service == "immich-memories" else GPU_COMPOSE
    return yaml.safe_load(source.read_text())["services"][service]["image"]


@pytest.mark.parametrize("device", ["cpu", "cuda"])
def test_each_device_selects_a_builder_and_a_runtime_stage(device: str) -> None:
    lines = instructions(DOCKERFILE.read_text())

    assert stage(f"builder-{device}")
    assert stage(f"prod-{device}")
    assert "FROM builder-${DEVICE} AS builder" in lines
    assert "FROM prod-${DEVICE} AS prod" in lines


def test_each_variant_installs_only_its_device_extra() -> None:
    cpu = " ".join(stage("builder-cpu"))
    cuda = " ".join(stage("builder-cuda"))
    build = " ".join(stage("builder"))
    assert "INFERENCE_EXTRA=editorial" in cpu
    assert "INFERENCE_EXTRA=editorial-cuda" in cuda
    # The lock export is scoped to exactly the selected extra (never --all-extras,
    # which would let the CPU and CUDA onnxruntime wheels meet), and its deps are
    # installed hash-pinned.
    assert '--extra "${INFERENCE_EXTRA}"' in build
    assert "--all-extras" not in build
    assert "--require-hashes -r /deps-hashes.txt" in build
    assert "pip check" in build
    assert "TORCH_INDEX=cpu" in cpu
    assert "TORCH_INDEX=cu126" in cuda
    assert '-r "docker/demucs-${DEVICE}-requirements.txt"' in build
    assert "from demucs.pretrained import get_model" in build
    # Build tools are removed only after all device dependencies have been checked.
    assert "pip uninstall -y pip wheel" in build
    assert "pip uninstall -y torch" not in build


def test_every_pip_install_in_the_builder_is_pinned() -> None:
    # Scorecard's PinnedDependencies accepts two shapes of `pip install`: one
    # checked by --require-hashes, or one naming only local wheel files. A local
    # source tree (`pip install ".[extra]"`) is neither, so the project is built
    # to a wheel first and that wheel installed with --no-deps.
    commands = [
        command.strip()
        for line in stage("builder")
        for command in line.removeprefix("RUN ").split("&&")
    ]
    installs = [command for command in commands if "pip install" in command]
    assert installs
    for install in installs:
        arguments = [word for word in install.split()[2:] if not word.startswith("-")]
        hashed = "--require-hashes" in install
        wheels_only = "--no-deps" in install and all(a.endswith(".whl") for a in arguments)
        assert hashed or wheels_only, install


def test_the_app_and_the_cuda_image_take_ffmpeg_from_the_same_place() -> None:
    # A render worker on another FFmpeg framed iPhone clips 10% wider than the app (#3247):
    # one base image by digest, one Debian package, one check of what came out.
    app = instructions((REPO_ROOT / "docker" / "Dockerfile").read_text())
    app_base = [line.split()[1] for line in app if line.startswith("FROM ")][-1]
    base = next(
        line.partition("=")[2]
        for line in instructions(DOCKERFILE.read_text())
        if line.startswith("ARG PYTHON_BASE=")
    )

    assert base == app_base
    cuda = stage("prod-cuda")
    assert cuda[0] == "FROM ${PYTHON_BASE} AS prod-cuda"
    for image in (app, cuda):
        install = next(line for line in image if re.search(r"apt-install\.sh ffmpeg\b", line))
        assert "sh /tmp/check-ffmpeg.sh" in install
        assert "source=docker/check-ffmpeg.sh" in install


FFMPEG_LISTINGS = {
    "-encoders": "libx264 libx265 prores_ks h264_nvenc hevc_nvenc aac",
    "-filters": (
        "scale_cuda hwupload hwdownload libplacebo zscale tonemap crop gblur normalize overlay "
        "drawtext tpad loudnorm sidechaincompress alimiter acrossfade"
    ),
}


def _check_ffmpeg(folder: Path, version: str, *, without: str = "") -> subprocess.CompletedProcess:
    lines = ["#!/bin/sh", 'case "$*" in', f"  -version) echo 'ffmpeg version {version} Built' ;;"]
    for option, names in FFMPEG_LISTINGS.items():
        listed = "".join(f" 'V.. {name}'" for name in names.split() if name != without)
        lines.append(f"  *{option}) printf '%s\\n'{listed} ;;")
    lines += ["  *-hwaccels) printf '%s\\n' cuda vulkan ;;", "esac"]
    ffmpeg = folder / "ffmpeg"
    ffmpeg.write_text("\n".join(lines) + "\n")
    ffmpeg.chmod(0o755)
    return subprocess.run(
        ["sh", str(REPO_ROOT / "docker" / "check-ffmpeg.sh")],
        env={**os.environ, "PATH": f"{folder}{os.pathsep}{os.environ['PATH']}"},
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize("version", ["7.1.6-0+deb13u1", "7.1", "7.1-3"])
def test_the_image_build_accepts_its_ffmpeg(tmp_path: Path, version: str) -> None:
    result = _check_ffmpeg(tmp_path, version)

    assert result.returncode == 0, result.stderr
    assert version in result.stdout


@pytest.mark.parametrize("version", ["6.1.1-3ubuntu5", "7.10", "8.1"])
def test_the_image_build_refuses_another_ffmpeg(tmp_path: Path, version: str) -> None:
    result = _check_ffmpeg(tmp_path, version)

    assert result.returncode == 1
    assert f"FFmpeg {version}, expected 7.1" in result.stderr


@pytest.mark.parametrize("name", ["hevc_nvenc", "scale_cuda", "libplacebo", "zscale"])
def test_the_image_build_refuses_an_ffmpeg_without_a_part_the_app_uses(
    tmp_path: Path, name: str
) -> None:
    result = _check_ffmpeg(tmp_path, "7.1.6", without=name)

    assert result.returncode == 1
    assert name in result.stderr


def test_the_cuda_variant_ships_a_cuda_runtime_with_cudnn() -> None:
    # onnxruntime-gpu's wheels are built against CUDA 12 and cuDNN 9; a base
    # without them loads and then has no CUDA provider to offer.
    base = next(
        line for line in instructions(DOCKERFILE.read_text()) if line.startswith("ARG CUDA_BASE=")
    )

    assert "nvidia/cuda:12." in base
    assert "cudnn" in base
    # Pinned by digest, like the app image's base: a mutable tag is a hole.
    assert "@sha256:" in base
    libraries = " ".join(stage("cuda-libraries"))
    cuda = " ".join(stage("prod-cuda"))
    assert libraries.startswith("FROM ${CUDA_BASE} ")
    assert "libcudnn*" in libraries
    assert "COPY --from=cuda-libraries /usr/local/cuda-12.8 /usr/local/cuda-12.8" in cuda
    assert "COPY --from=cuda-libraries /opt/cuda-extra /usr/local/cuda-12.8/" in cuda
    # NVIDIA's image tells the container toolkit which drivers can run it; ours still does.
    assert 'NVIDIA_REQUIRE_CUDA="cuda>=12.8 ' in cuda


def test_cuda_ships_a_pinned_caption_runtime_and_its_shared_libraries() -> None:
    runtime = next(
        line
        for line in instructions(DOCKERFILE.read_text())
        if line.startswith("ARG CAPTION_RUNTIME=")
    )
    assert "server-cuda-b10920@sha256:" in runtime
    cuda = " ".join(stage("prod-cuda"))
    assert "COPY --from=caption-runtime /app /opt/llama" in cuda
    assert "LD_LIBRARY_PATH=/opt/llama:/usr/local/cuda/lib64" in cuda
    assert "libgomp1" in cuda


def test_the_cuda_jit_cache_outlives_the_container_and_is_bounded() -> None:
    cuda = " ".join(stage("prod-cuda"))

    assert "CUDA_CACHE_PATH=/cache/cuda-jit" in cuda
    assert "CUDA_CACHE_MAXSIZE=536870912" in cuda
    # Inert on cpu, so it must not be set where it would only confuse.
    assert "CUDA_CACHE" not in " ".join(stage("prod-cpu"))


def test_the_image_publishes_the_port_the_caption_default_already_names() -> None:
    prod = " ".join(stage("prod"))

    assert f"EXPOSE {PORT}" in prod
    assert f"IMMICH_MEMORIES_INFERENCE_PORT={PORT}" in prod
    # The service's own default is loopback; a container has to bind wider.
    assert "IMMICH_MEMORIES_INFERENCE_HOST=0.0.0.0" in prod


def test_the_healthcheck_needs_nothing_the_slim_image_lacks() -> None:
    healthcheck = next(line for line in stage("prod") if line.startswith("HEALTHCHECK"))

    assert "python -c" in healthcheck
    assert "curl" not in healthcheck


def test_the_service_tree_is_importable_in_the_image() -> None:
    prod = " ".join(stage("prod"))

    assert "COPY services/inference /app/services/inference" in prod
    assert "PYTHONPATH=/app/services/inference" in prod


def test_cuda_can_run_the_combined_worker_without_changing_standalone_inference() -> None:
    prod = " ".join(stage("prod"))
    models = " ".join(stage("bundled-cuda-models"))
    cuda = " ".join(stage("prod-cuda"))
    assert "COPY services/render-worker/immich_memories_render_worker" in prod
    assert "PYTHONPATH=/app/services/inference:/app/services/render-worker" in prod
    assert "install_script_fonts" in models
    assert "IMMICH_MEMORIES_FONTS_DIR=/opt/immich-models/fonts" in cuda
    assert 'CMD ["python", "-m", "immich_memories_inference"]' in prod


def test_combined_compose_uses_one_address_and_one_gpu_allocation() -> None:
    deployment = yaml.safe_load(
        (REPO_ROOT / "services/inference/compose.gpu-worker.yaml").read_text()
    )
    assert set(deployment["services"]) == {"gpu-worker"}
    worker = deployment["services"]["gpu-worker"]
    assert worker["command"] == ["python", "-m", "immich_memories_inference.gpu_worker"]
    assert len(worker["ports"]) == 1
    assert worker["environment"]["NVIDIA_DRIVER_CAPABILITIES"] == "compute,video,utility,graphics"
    devices = worker["deploy"]["resources"]["reservations"]["devices"]
    assert devices == [{"driver": "nvidia", "count": 1, "capabilities": ["gpu"]}]
    assert "/render/health" in str(worker["healthcheck"])


def test_the_model_cache_is_a_volume_the_service_user_can_write() -> None:
    prod = " ".join(stage("prod"))

    assert "IMMICH_MEMORIES_INFERENCE_CACHE_DIR=/cache" in prod
    assert "chown -R immich:immich /cache" in prod
    # CPU downloads persist; CUDA's immutable weights survive an empty cache mount.
    cpu = " ".join(stage("prod-cpu"))
    cuda = " ".join(stage("prod-cuda"))
    assert "IMMICH_MEMORIES_INFERENCE_DETECTOR_CACHE_DIR=/cache/huggingface" in cpu
    assert "IMMICH_MEMORIES_INFERENCE_DETECTOR_CACHE_DIR=/opt/immich-models/huggingface" in cuda
    assert "COPY --from=bundled-cuda-models /opt/immich-models /opt/immich-models" in cuda
    assert "HF_HUB_OFFLINE=1" in cuda
    assert compose_service()["volumes"] == ["immich-memories-model-cache:/cache"]


def test_the_cuda_image_reads_the_demucs_weights_it_bundles() -> None:
    # Demucs 4.1 fetches htdemucs from the Hugging Face hub into the hub cache, not
    # TORCH_HOME (#3099). The bundle has to land in the cache the offline worker
    # reads, or the first separation tries the network and the CUDA worker loses stems.
    models = " ".join(stage("bundled-cuda-models"))
    cuda = " ".join(stage("prod-cuda"))
    assert "HF_HUB_CACHE=/opt/immich-models/huggingface" in models
    assert "load_pretrained('htdemucs')" in models
    assert "HF_HUB_CACHE=/opt/immich-models/huggingface" in cuda


def test_compose_keeps_the_hugging_face_caches_on_the_model_volume() -> None:
    # Left to itself huggingface_hub puts its hub, xet and assets caches under
    # $HOME, which here is the container's writable layer: every recreate
    # re-downloads the snapshot the volume was supposed to hold. The Kubernetes
    # overlay sets the same variable, where $HOME is read-only and it is fatal.
    assert compose_service()["environment"]["HF_HOME"] == "/cache/huggingface"


def test_the_backends_are_cpu_and_a_cuda_device_reservation() -> None:
    backends = yaml.safe_load(HWACCEL.read_text())["services"]

    assert backends == {
        "cpu": {},
        "cuda": {
            "deploy": {
                "resources": {
                    "reservations": {
                        "devices": [{"driver": "nvidia", "count": 1, "capabilities": ["gpu"]}]
                    }
                }
            }
        },
    }


def test_the_published_compose_file_reads_no_file_beside_itself() -> None:
    # Released tier files must work in an empty directory without checkout-only
    # helpers. The real Compose matrix proves the merge; this rejects extends.
    assert "extends" not in compose_service()


def test_the_released_cuda_reservation_matches_the_checkout_hwaccel_overlay() -> None:
    cuda = yaml.safe_load(HWACCEL.read_text())["services"]["cuda"]
    released = yaml.safe_load(CUDA_COMPOSE.read_text())["services"][SERVICE]
    assert released["deploy"]["resources"] == cuda["deploy"]["resources"]


def test_the_compose_service_publishes_inference_on_loopback_only() -> None:
    # The service holds no credential, but it will answer anything that reaches
    # it. Reaching it from another machine is a deliberate edit, as with the UI.
    assert compose_service()["ports"] == [f"127.0.0.1:{PORT}:{PORT}"]


def test_the_quickstart_does_not_start_optional_model_services() -> None:
    assert set(yaml.safe_load(COMPOSE.read_text())["services"]) == {"immich-memories"}
    assert "profiles" not in compose_service()


def test_compose_pulls_the_inference_image_the_release_actually_publishes() -> None:
    """The compose name must be the name the manifest job pushes, segment for segment.

    They drifted: compose said `...-generator-inference` where the workflow pushes
    `...-generator/inference`, a path segment rather than a hyphen. Nothing failed
    in CI, because the only thing that resolves the name is a self-hoster running
    the optional GPU tier alongside the base file, against a manifest
    that has never existed.
    """
    workflow = yaml.safe_load((REPO_ROOT / ".github/workflows/release.yml").read_text())
    step = next(
        s
        for s in workflow["jobs"]["inference-manifest"]["steps"]
        if s.get("name") == "Create and push manifests"
    )
    # The app image is `ghcr.io/<github.repository>`, so it resolves the template.
    repository = compose_image("immich-memories").removeprefix("ghcr.io/").split(":")[0]
    published = step["env"]["IMAGE"].replace("${{ github.repository }}", repository)

    reference = compose_image(SERVICE)
    image, _, tag = reference.partition(":")

    assert image == published, f"{reference} is not published; the release pushes {published}"
    # The default and the documented GPU override must both be tags a release moves.
    assert re.fullmatch(r"\$\{IMMICH_MEMORIES_VERSION:-\d+\.\d+\.\d+(-rc\.\d+)?\}", tag)
    release_tags = set(re.findall(r"-t \$IMAGE:([^\s\"]+)", step["run"]))
    assert {"latest", "latest-cuda"} <= release_tags


def test_inference_only_analysis_cannot_create_a_release(tmp_path, monkeypatch):
    import shutil

    workflow = yaml.safe_load((REPO_ROOT / ".github/workflows/release.yml").read_text())
    step = next(s for s in workflow["jobs"]["analyze"]["steps"] if s.get("id") == "analyze")
    fake_git = tmp_path / "git"
    fake_git.write_text("#!/bin/sh\nexit 0\n")
    fake_git.chmod(0o755)
    # The analyze step runs the tracked script; the temp checkout gets a copy.
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    shutil.copy(REPO_ROOT / "scripts" / "release_analyze.py", scripts / "release_analyze.py")
    output = tmp_path / "outputs"
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("INFERENCE_ONLY", "true")
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    monkeypatch.setenv("FORCE_VERSION", "major")
    monkeypatch.setenv("GITHUB_SHA", "abcdef0123456789")
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    subprocess.run(["bash", "-e", "-c", step["run"]], cwd=tmp_path, check=True, capture_output=True)
    assert output.read_text().splitlines() == [
        "should_release=false",
        "next_version=0+gabcdef0123456789",
    ]
    assert step["env"]["INFERENCE_ONLY"] == "${{ inputs.inference_only }}"
    guard = workflow["jobs"]["inference-build"]["if"]
    assert "!cancelled()" in guard
    assert "needs.docker-build.result == 'success'" in guard
    # The intentionally skipped app-image ancestors must not skip successful
    # inference manifests through GitHub's implicit success() condition.
    manifest_guard = workflow["jobs"]["inference-manifest"].get("if", "")
    assert "!cancelled()" in manifest_guard
    assert "needs.inference-build.result == 'success'" in manifest_guard


def test_inference_digest_artifacts_round_trip_to_separate_manifests(tmp_path, monkeypatch):
    workflow = yaml.safe_load((REPO_ROOT / ".github/workflows/release.yml").read_text())
    build = next(
        s
        for s in workflow["jobs"]["inference-build"]["steps"]
        if s.get("uses") == "./.github/actions/push-image-digest"
    )
    assert build["with"]["artifact"].startswith("inference-digests-${{ matrix.device }}-")
    action = yaml.safe_load(
        (REPO_ROOT / ".github/actions/push-image-digest/action.yml").read_text()
    )
    export = next(s for s in action["runs"]["steps"] if s.get("name") == "Export digest")
    digests = tmp_path / "digests"
    expected = {"cpu": [], "cuda": []}
    image = "ghcr.io/example/inference"
    for index, device in enumerate(("cpu", "cpu", "cuda")):
        digest = "sha256:" + str(index) * 64
        directory = digests / f"inference-digests-{device}-{index}"
        script = export["run"].replace("/tmp/digests", str(directory))
        script = script.replace("${{ steps.build.outputs.digest }}", digest)
        subprocess.run(["bash", "-e", "-c", script], check=True, capture_output=True)
        names = [p.name for p in directory.iterdir()]
        assert names == [digest.removeprefix("sha256:")], "Artifact filenames must be portable"
        expected[device].append(f"{image}@{digest}")

    calls = tmp_path / "docker-calls"
    docker = tmp_path / "docker"
    docker.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$DOCKER_CALLS"\n')
    docker.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("DOCKER_CALLS", str(calls))
    monkeypatch.setenv("IMAGE", image)
    monkeypatch.setenv("INFERENCE_ONLY", "true")
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    monkeypatch.setenv("GITHUB_SHA", "abcdef0123456789")
    manifest = next(
        s
        for s in workflow["jobs"]["inference-manifest"]["steps"]
        if s.get("name") == "Create and push manifests"
    )
    script = manifest["run"].replace("/tmp/digests", str(digests))
    subprocess.run(["bash", "-e", "-c", script], check=True, capture_output=True)
    cpu, cuda = [line.split() for line in calls.read_text().splitlines()]
    assert cpu[3:5] == ["--metadata-file", str(tmp_path / "cpu-manifest.json")]
    assert cuda[3:5] == ["--metadata-file", str(tmp_path / "cuda-manifest.json")]
    cpu = cpu[:3] + cpu[5:]
    cuda = cuda[:3] + cuda[5:]
    assert cpu[:5] == ["buildx", "imagetools", "create", "-t", f"{image}:sha-abcdef012345"]
    assert cuda[:5] == ["buildx", "imagetools", "create", "-t", f"{image}:sha-abcdef012345-cuda"]
    assert sorted(cpu[5:]) == expected["cpu"]
    assert cuda[5:] == expected["cuda"]
