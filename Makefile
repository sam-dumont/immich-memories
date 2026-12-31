# Makefile for immich-memories
# Uses uv for fast Python package management
export PYTHONUNBUFFERED=1

.PHONY: test-intel-gpu workflow-guard docs-voice notices notices-check help install dev dev-ci dev-test run preflight parity docs-cli-check docs-config-check test test-extras test-cov test-cov-xml test-junit test-integration test-integration-auth test-integration-photos test-integration-audio test-integration-audio-mixing test-integration-audio-mixing-image-ffmpeg test-integration-titles test-fast benchmark benchmark-perf benchmark-steps benchmark-assembly benchmark-titles benchmark-titles-json benchmark-pipeline benchmark-json benchmark-submit lint format typecheck check launch-check launch-check-ci launch-check-ci-postgres clean clean-all build build-check docker docker-run docker-shell compose-check file-length complexity cognitive-complexity security-lint bandit-ci semgrep dead-code duplication refurb dep-check arch-check private-imports python-versions-check diff-cover diff-cover-ci integration-coverage-for-diff ci-scope ci critique ensure-dev commitlint privacy-gate pip-audit install-resolve-check docs-install docs-dev docs-build docs-check docs-cli demo-video playwright-install e2e e2e-full screenshots demo-output demo-output-trip capability-matrix

# Default target
help:
	@echo "Usage: make [target]"
	@echo ""
	@echo "Development:"
	@echo "  install      Install production dependencies"
	@echo "  dev          Install all dependencies (including dev)"
	@echo "  run          Run the web client (immich-memories ui)"
	@echo "  cli          Run the CLI tool"
	@echo "  preflight    Check all provider connections (Immich, Ollama, etc.)"
	@echo ""
	@echo "Testing:"
	@echo "  test         Run all tests"
	@echo "  test-cov     Run tests with coverage report"
	@echo "  test-fast    Run tests without slow integration tests"
	@echo "  benchmark         Run pytest-benchmark suite"
	@echo "  benchmark-perf    Run assembly performance benchmarks (requires FFmpeg)"
	@echo "  benchmark-assembly  Assembly benchmarks → tests/benchmark-assembly.json"
	@echo "  benchmark-pipeline  Pipeline benchmarks → tests/benchmark-pipeline.json (Immich)"
	@echo "  benchmark-titles    Title benchmarks → tests/benchmark-titles.json"
	@echo "  benchmark-json    Run all benchmarks, produce JSON for CI"
	@echo "  benchmark-submit  Submit local benchmark results to GitHub"
	@echo ""
	@echo "Code Quality:"
	@echo "  lint         Run ruff linter"
	@echo "  format       Format code with ruff"
	@echo "  typecheck    Run mypy type checker"
	@echo "  file-length  Check all .py files are ≤800 lines"
	@echo "  complexity   Check cyclomatic complexity (Xenon grade C)"
	@echo "  dead-code    Detect dead code (Vulture)"
	@echo "  security-lint Run Bandit security linter"
	@echo "  privacy-gate Scan the staged diff for private terms (denylist lives outside the repo)"
	@echo "  commitlint   Validate commit messages (conventional commits)"
	@echo "  pip-audit    Check dependencies for known vulnerabilities"
	@echo "  install-resolve-check Resolve the documented installs against PyPI (needs network)"
	@echo "  check        Run all checks (lint + format + type + length + complexity + test)"
	@echo "  launch-check Run every local launch gate (check + package + docs + E2E)"
	@echo "  launch-check-ci-postgres  The hermetic launch check with the store on PostgreSQL"
	@echo "  ci           Full CI pipeline (check + dead-code + security-lint)"
	@echo ""
	@echo "Building:"
	@echo "  build        Build the package"
	@echo "  docker       Build Docker image"
	@echo "  docker-run   Run Docker container"
	@echo "  compose-check Check docker-compose.yml parses on its own, with nothing beside it"
	@echo "  workflow-guard Check every workflow job skips in the private GPU mirror"
	@echo ""
	@echo "Cache Management:"
	@echo "  clean-video-cache     Clear video file cache"
	@echo "  clean-thumbnail-cache Clear thumbnail cache"
	@echo "  clean-all-cache       Clear all caches"
	@echo ""
	@echo "Documentation:"
	@echo "  docs-install Install docs site dependencies"
	@echo "  docs-dev     Start docs dev server"
	@echo "  docs-build   Build docs site for production"
	@echo "  docs-check   Validate docs build (used in CI)"
	@echo ""
	@echo "E2E Tests (Playwright):"
	@echo "  playwright-install  Install Playwright browsers"
	@echo "  e2e                 Run the required hermetic launch smoke"
	@echo "  e2e-full            Run ALL E2E and optional visual flows (~10min)"
	@echo "  screenshots         Capture optional UI screenshots (light + dark)"
	@echo ""
	@echo "Cleanup:"
	@echo "  clean        Remove build artifacts"
	@echo "  clean-all    Remove everything (build + cache + venv)"

# ===============================================================# Development
# ===============================================================
install:
	uv sync --no-dev

# A source checkout builds its own web client (#1580): it is not committed.
dev:
	uv sync --extra all --extra mac --extra dev
	@command -v npm >/dev/null || { echo "make dev builds the web client and needs Node 22 (npm)."; \
		echo "Install Node, or run 'uv sync --extra all --extra mac --extra dev' for the Python side only."; exit 1; }
	$(MAKE) --no-print-directory web-client

.PHONY: install-acestep check-local-audio
install-acestep:  ## Install the tested ACE-Step 1.5 inference stack and local Demucs
	uv sync --extra demucs --inexact
	uv venv --python 3.12 --allow-existing .venv-acestep
	uv pip install --python .venv-acestep/bin/python --no-deps \
	  'ace-step @ git+https://github.com/ace-step/ACE-Step-1.5.git@v0.1.8'
	uv pip install --python .venv-acestep/bin/python $(if $(filter Linux,$(shell uname -s)),--torch-backend cu126) -e '.[demucs]' \
	  'accelerate>=1.12.0' 'diffusers>=0.37.0' diskcache 'loguru>=0.7.3' \
	  'soundfile>=0.13.1' 'scipy>=1.10.1' 'numba>=0.63.1' 'matplotlib>=3.7.5' \
	  'einops>=0.8.1' \
	  'mlx>=0.25.2' 'mlx-lm>=0.20.0' 'pytorch-wavelets>=1.3.0' \
	  'pywavelets>=1.9.0' toml 'torch==2.13.0' 'torchvision==0.28.0' 'torchaudio==2.11.0' \
	  'transformers>=4.51.0,<4.58.0' 'typer-slim>=0.21.1' \
	  'vector-quantize-pytorch>=1.27.15'
	@.venv-acestep/bin/python -c "from acestep.handler import AceStepHandler; from acestep.llm_inference import LLMHandler; from demucs.pretrained import get_model; import torch, torchvision.ops as o; o.nms(torch.zeros((0,4)), torch.zeros((0,)), 0.5); print('Local ACE-Step and Demucs imports OK')"

# ACE Music V1 Flash makes the film music. It runs from its own sibling environment, like ACE-Step
# above: Flash needs a newer Transformers than the editor does. The weights are shared between
# checkouts (ACEMUSIC_MODELS_DIR, else ~/.local/share/acemusic/models).
FLASH_REF ?= v0.3.2
.PHONY: install-flash
install-flash:  ## Install ACE Music V1 Flash (the film music model) and download its weights
	uv sync --extra demucs --inexact
	FLASH_REF=$(FLASH_REF) sh scripts/install_flash.sh

.PHONY: install-flash-service
install-flash-service:  ## Install what a Flash service needs, in a folder of its own (no stems, no dev tools)
	uv sync --no-dev
	FLASH_REF=$(FLASH_REF) sh scripts/install_flash.sh

check-local-audio:  ## Generate 15 seconds locally and verify all four Demucs stems
	uv run python scripts/validate_local_audio.py $(AUDIO_CHECK_ARGS)

# Install dev tools only (no GPU/CUDA/editorial deps — for CI quality gates).
# --locked: CI must install exactly what uv.lock pins, since that is what
# `make pip-audit` audits. Without it a fresh resolve can install something
# the audit never saw.
dev-ci:
	uv sync --extra dev --locked

# Install dev for CI test jobs. The GPU title kernels are a base dependency, so
# there is no extra to add for them. The editorial extra stays out: onnxruntime
# and torch are imported inside the functions that need them, so the unit suite
# runs without either.
dev-test:
	uv sync --extra dev --locked

# The assembly suite exercises the real local speech detector as well as FFmpeg.
.PHONY: dev-test-integration
dev-test-integration:
	uv sync --extra dev --extra editorial --locked

# The feature tests check the bundled-track fallback, so they need the music extra's tracks, and
# the speech detector: a Live Photo nobody listened to stays out of a group.
.PHONY: dev-test-features
dev-test-features:
	uv sync --extra dev --extra music --extra editorial --locked

# Install every runtime extra `make notices` reads licences from, for the Dependabot
# notices workflow. A dev-ci install leaves the extras out, and a new version of a
# package that isn't installed has no metadata and no cached line: UNKNOWN. On Linux
# `mac` installs nothing and `editorial-cuda` (onnxruntime-gpu) conflicts with `all`;
# both fall back to the generator's reviewed table.
.PHONY: dev-notices
dev-notices:
	uv sync --extra all --extra mac --locked

# Install with macOS-specific extras (Apple Vision, Metal GPU, etc.)
dev-mac:
	uv sync --extra all-mac --extra dev

run:
	uv run immich-memories ui

run-debug:
	uv run immich-memories ui --log-level DEBUG

cli:
	uv run immich-memories --help

preflight:
	uv run immich-memories preflight -v

# ===============================================================# Testing
# ===============================================================
# The unit suite runs on TEST_WORKERS xdist workers, each with its own sealed home and store.
# CI (CI=true) uses every core. A laptop defaults to half its cores, since several worktrees'
# pre-commit hooks may run the suite at once on one machine. TEST_WORKERS=0 runs it in this
# process, e.g. under a debugger. No test may lean on one that ran before it, or on its worker.
ifndef TEST_WORKERS
ifeq ($(CI),true)
TEST_WORKERS := auto
else
TEST_WORKERS := $(shell python3 -c "import os; print(max(1, (os.cpu_count() or 2) // 2))")
endif
endif
PYTEST_WORKERS = -n $(TEST_WORKERS)
# The FFmpeg-only integration folders spread the same way, a whole file per worker: a module's
# fixtures render media its tests share, and the perf modules write their results as they end.
# The suites that read a configured Immich (pipeline, cli, live photos) stay in one process:
# they run against the developer's own library and store, which parallel runs would share.
# So does auth: 13 tests in 8 s, where each worker's own OIDC server costs more than it saves.
INTEGRATION_WORKERS ?= $(TEST_WORKERS)
INTEGRATION_PARALLEL = -n $(INTEGRATION_WORKERS) --dist loadfile

test:
	uv run pytest $(PYTEST_WORKERS) -v

# The store suite (tests/store/) on each backend it supports. `make test` runs it on SQLite
# already; these run it alone, and `test-store` adds PostgreSQL. With
# IMMICH_MEMORIES_TEST_DATABASE_URL unset it starts a throwaway postgres:16 on a free port
# (data on tmpfs) and removes it however the run ends. Each test uses its own schema.
STORE_TEST_POSTGRES_IMAGE := docker.io/library/postgres:16@sha256:1a6ab3f5345eb6dbe04a1349529caabdb0ab09293a09590fad07b2246bfa4b54
STORE_TEST_PYTEST = uv run pytest tests/store/ $(PYTEST_WORKERS) -v -rs -p no:cacheprovider

.PHONY: test-store test-store-sqlite test-store-pg-client
test-store-sqlite:  ## Run the store suite on SQLite only (fast, no Docker)
	env -u IMMICH_MEMORIES_TEST_DATABASE_URL $(STORE_TEST_PYTEST)

# The backup drill runs pg_dump/pg_restore against that server: the client must be at least
# its major. CI installs exactly 16 and says so; a Mac gets a new enough one from Homebrew.
STORE_TEST_PG_MAJOR := 16
test-store-pg-client:
	@version=$$(pg_dump --version 2>/dev/null | sed -E 's/[^0-9]*([0-9]+).*/\1/'); \
	if [ -z "$$version" ] || [ "$$version" -lt $(STORE_TEST_PG_MAJOR) ]; then \
		echo "test-store needs pg_dump $(STORE_TEST_PG_MAJOR)+ on PATH for the backup drill (found: $${version:-none})."; \
		echo "On a Mac: brew install libpq, then run: PATH=\"\$$(brew --prefix libpq)/bin:\$$PATH\" make test-store"; \
		echo "On Debian/Ubuntu: install postgresql-client-$(STORE_TEST_PG_MAJOR) and put /usr/lib/postgresql/$(STORE_TEST_PG_MAJOR)/bin first on PATH."; \
		exit 1; \
	fi

test-store: test-store-pg-client  ## Run the store suite on SQLite and PostgreSQL (starts postgres:16 in Docker unless IMMICH_MEMORIES_TEST_DATABASE_URL is set)
	scripts/with_throwaway_postgres.sh IMMICH_MEMORIES_TEST_DATABASE_URL $(STORE_TEST_POSTGRES_IMAGE) -- \
		$(STORE_TEST_PYTEST)

# The built image, run the way a self-hoster runs it (tests/container/): the repo's
# docker-compose.yml on a volume a pre-store install left, upgraded on first start,
# `store backup`/`restore` inside the image, and the trigger API called the way the
# Kubernetes CronJob calls it. CONTAINER_E2E_DATABASE=sqlite|postgresql picks the store;
# postgresql switches on the compose file's own PostgreSQL example. CONTAINER_E2E_BUILD=0
# reuses an image already built or loaded under CONTAINER_E2E_IMAGE.
CONTAINER_E2E_IMAGE ?= immich-memories:container-e2e
CONTAINER_E2E_DATABASE ?= sqlite
CONTAINER_E2E_BUILD ?= 1
# A checkout version with a + refuses to upgrade a filled store. Exercise a candidate.
CONTAINER_E2E_VERSION ?= 0.0.0rc1

# One CPU-only film rendered inside a built app image, against the hermetic fake Immich.
# The release and the nightly run it on the exact digest they are about to tag.
.PHONY: docker-smoke
docker-smoke:  ## Render one film inside an app image (SMOKE_IMAGE=ghcr.io/...@sha256:...)
	@[ -n "$(SMOKE_IMAGE)" ] || { echo "SMOKE_IMAGE must name the image to smoke-test"; exit 2; }
	uv run python scripts/docker_smoke.py --image "$(SMOKE_IMAGE)" --timeout 1200

.PHONY: test-container test-container-image
test-container-image:  ## Build the image the container suite runs (editorial extra only)
	docker build -f docker/Dockerfile -t $(CONTAINER_E2E_IMAGE) \
		--build-arg APP_VERSION=$(CONTAINER_E2E_VERSION) \
		--build-arg INSTALL_EXTRAS=editorial .

test-container:  ## Run the built image from docker-compose.yml: upgrade, store backup/restore, trigger API (CONTAINER_E2E_DATABASE=sqlite|postgresql)
	@case "$(CONTAINER_E2E_DATABASE)" in sqlite|postgresql) ;; \
		*) echo "CONTAINER_E2E_DATABASE must be sqlite or postgresql"; exit 2 ;; esac
	@[ "$(CONTAINER_E2E_BUILD)" = 0 ] || $(MAKE) --no-print-directory test-container-image
	IMMICH_MEMORIES_CONTAINER_IMAGE=$(CONTAINER_E2E_IMAGE) IMMICH_MEMORIES_CONTAINER_DATABASE=$(CONTAINER_E2E_DATABASE) \
		uv run pytest tests/container/ -v -m container --tb=short -p no:cacheprovider \
		--junitxml=tests/container-$(CONTAINER_E2E_DATABASE)-junit.xml

# Only what the torch-family extras unlock. The plain `test` matrix already
# runs the whole suite on three Pythons and two OSes; running it again here
# is what exhausted the runner. A CLI -m replaces addopts, so the integration
# and e2e exclusions are restated rather than inherited.
test-extras:
	uv run pytest -v -m "extras and not integration and not e2e"

benchmark:
	uv run pytest tests/benchmarks/ -v --benchmark-only

benchmark-perf:  ## Run assembly performance benchmarks (requires FFmpeg)
	uv run pytest tests/integration/assembly/test_perf_assembly.py -v -m integration \
		--log-cli-level=INFO --tb=short

benchmark-steps:  ## Per-step pipeline timing benchmark (requires FFmpeg, no Immich)
	uv run pytest tests/integration/assembly/test_perf_steps.py -v -m integration \
		--log-cli-level=INFO --tb=short

benchmark-titles:  ## Title rendering drill-down: content-backed vs gradient (requires FFmpeg)
	uv run pytest tests/integration/assembly/test_perf_title_drilldown.py -v -m integration \
		--log-cli-level=INFO --tb=short

benchmark-pipeline:  ## Full pipeline benchmark with Immich (requires FFmpeg + Immich)
	uv run pytest tests/integration/pipeline/test_perf_pipeline.py -v -m integration \
		--log-cli-level=INFO --tb=short

benchmark-assembly:  ## Assembly benchmarks → tests/benchmark-assembly.json
	uv run pytest tests/integration/assembly/test_perf_assembly.py -v -m integration \
		--log-cli-level=INFO --tb=short

benchmark-titles-json:  ## Title benchmarks → tests/benchmark-titles.json
	uv run pytest tests/integration/titles/test_perf_titles.py -v -m integration \
		--log-cli-level=INFO --tb=short

benchmark-json: benchmark-assembly benchmark-titles-json  ## Run all benchmarks, produce JSON for CI (no Immich)

benchmark-json-full: benchmark-assembly benchmark-titles-json benchmark-pipeline  ## All benchmarks including pipeline (requires Immich)
	@echo ""
	@echo "Benchmark JSON files:"
	@ls -la tests/benchmark-*.json 2>/dev/null || echo "  (none found — benchmarks may have been skipped)"

.PHONY: effects-bench effects-bench-container
effects-bench:  ## What each dynamic effect costs to draw here (BENCH_ARGS="--cpu --json bench.json")
	uv run python scripts/effects_bench.py $(BENCH_ARGS)

# A stand-in for a small NAS: the image with 4 processors and 4 GB, no graphics chip, and this
# checkout's code. A real NAS has slower processors.
BENCH_IMAGE ?= $(CONTAINER_E2E_IMAGE)
effects-bench-container:  ## The same in an app image, 4 processors and 4 GB (BENCH_IMAGE=ghcr.io/...)
	docker run --rm --network none --cpus 4 --memory 4g --memory-swap 4g --entrypoint python \
		-e PYTHONPATH=/bench/src -e PYTHONDONTWRITEBYTECODE=1 \
		-v "$(CURDIR)/src:/bench/src:ro" -v "$(CURDIR)/scripts:/bench/scripts:ro" \
		-v "$(CURDIR)/tests/e2e/fixtures/library:/bench/tests/e2e/fixtures/library:ro" \
		$(BENCH_IMAGE) /bench/scripts/effects_bench.py --cpu $(BENCH_ARGS)

.PHONY: benchmark-preview-reuse
benchmark-preview-reuse:  ## Measure stage-wise still decode reuse (public JPEG fixtures only)
	uv run python scripts/benchmark_preview_reuse.py $(BENCHMARK_ARGS)

.PHONY: benchmark-preview-contracts
benchmark-preview-contracts:  ## Compare existing still decoder contracts on generated images
	uv run python scripts/benchmark_preview_contracts.py

benchmark-submit:  ## Submit local benchmark results to GitHub (for non-CI runners)
	@RUNNER_NAME=$${BENCHMARK_RUNNER:-$$(hostname)}; \
	BRANCH=$$(git rev-parse --abbrev-ref HEAD); \
	SHA=$$(git rev-parse --short HEAD); \
	echo "Submitting benchmarks from $$RUNNER_NAME ($$BRANCH@$$SHA)..."; \
	if [ -f tests/perf-results.json ]; then \
		echo "  Uploading full assembly reproduction metadata..."; \
		gh api repos/:owner/:repo/actions/workflows/benchmark.yml/dispatches \
			-f ref=main \
			-f "inputs[runner]=$$RUNNER_NAME" \
			-f "inputs[suite]=assembly" \
			-f "inputs[sha]=$$SHA" \
			-f "inputs[results]=$$(cat tests/perf-results.json)" \
		&& echo "    ✓ assembly submitted" \
		|| echo "    ✗ assembly failed (is GH_TOKEN set?)"; \
	else \
		echo "  ✗ assembly skipped: tests/perf-results.json is required"; \
	fi; \
	if [ -f tests/benchmark-titles.json ]; then \
		echo "  ! titles skipped: full reproduction metadata is not exported yet"; \
	fi

test-integration-live-photos:  ## Run ONLY live photo merge tests (~30s, needs Immich)
	uv run pytest tests/integration/live_photos/ -v -s -m integration --log-cli-level=INFO --tb=short \
		--cov=src/immich_memories --cov-branch --cov-report=xml:tests/live-photos-coverage.xml --cov-fail-under=0 \
		--junitxml=tests/live-photos-junit.xml

capability-matrix:  ## Render one video per capability against your library (local only, ~30min)
	uv run python scripts/capability_matrix.py --album "$(ALBUM)" $(if $(ONLY),--only $(ONLY),)

test-integration-photos:  ## Run ONLY photo animation tests (~20s, FFmpeg only)
	uv run pytest tests/integration/photos/ $(INTEGRATION_PARALLEL) -v -s -m integration --log-cli-level=INFO --tb=short \
		--cov=src/immich_memories --cov-branch --cov-report=xml:tests/photos-coverage.xml --cov-fail-under=0 \
		--junitxml=tests/photos-junit.xml

test-integration-assembly:  ## Run ONLY FFmpeg assembly tests (~10s, no Immich needed)
	uv run pytest tests/integration/assembly/ $(INTEGRATION_PARALLEL) -v -s -m integration --log-cli-level=INFO --tb=short \
		--cov=src/immich_memories --cov-branch --cov-report=xml:tests/assembly-coverage.xml --cov-fail-under=0 \
		--junitxml=tests/assembly-junit.xml

test-integration-pipeline:  ## Run ONLY pipeline tests (~60s, needs Immich + FFmpeg)
	uv run pytest tests/integration/pipeline/ -v -s -m integration --log-cli-level=INFO --tb=short \
		--cov=src/immich_memories --cov-branch --cov-report=xml:tests/pipeline-coverage.xml --cov-fail-under=0 \
		--junitxml=tests/pipeline-junit.xml

test-integration-cli:  ## Run ONLY CLI generate tests (SLOW ~15min, needs Immich + full pipeline)
	uv run pytest tests/integration/cli/ -v -s -m integration --log-cli-level=INFO --tb=short \
		--cov=src/immich_memories --cov-branch --cov-report=xml:tests/cli-coverage.xml --cov-fail-under=0 \
		--junitxml=tests/cli-junit.xml

test-integration-auth:  ## Run ONLY auth integration tests (~10s, no external deps)
	uv run pytest tests/integration/auth/ -v -s -m integration --log-cli-level=INFO --tb=short \
		--cov=src/immich_memories --cov-branch --cov-report=xml:tests/auth-coverage.xml --cov-fail-under=0 \
		--junitxml=tests/auth-junit.xml

test-integration-audio-mixing:  ## Run ONLY FFmpeg audio mixing tests (~5s, no ML models needed)
	uv run pytest tests/integration/audio_mixing/ $(INTEGRATION_PARALLEL) -v -s -m integration --log-cli-level=INFO --tb=short \
		--cov=src/immich_memories --cov-branch --cov-report=xml:tests/audio-mixing-coverage.xml --cov-fail-under=0 \
		--junitxml=tests/audio-mixing-junit.xml

# WHY (#3114): CI's other legs run on Ubuntu's FFmpeg 6.1, and the published image ships
# Debian's FFmpeg 7, whose threaded input reading cut audio joins and ducked music short
# where 6.1 never did.
# 6.1 also ignores the crop iPhone clips carry (#3247), so the framing test skips there and
# runs here: the CUDA image takes its FFmpeg from the same base and package.
# This leg runs the same suite on docker/Dockerfile's own runtime base with the ffmpeg
# package installed as the image installs it, so the two can't drift apart. The checkout
# is copied into the container: the build hook writes _version.py, and the host's
# .venv is for the host.
IMAGE_FFMPEG_BASE = $(shell awk '$$1 == "FROM" && $$2 ~ /^python:/ { base = $$2 } END { print base }' docker/Dockerfile)

.PHONY: test-container-crop
test-container-crop:  ## Check a cropped iPhone clip is framed the same on every decode path here
	uv run pytest tests/integration/assembly/test_container_crop_real.py -v -m integration --tb=short

.PHONY: test-integration-audio-mixing-image-ffmpeg
test-integration-audio-mixing-image-ffmpeg:  ## Run the audio mixing and framing tests on the images' FFmpeg (Docker)
	docker run --rm -v "$(CURDIR)":/src:ro \
		-e CI -e UV_PROJECT_ENVIRONMENT=/opt/venv -e SETUPTOOLS_SCM_PRETEND_VERSION=0.0.0 \
		$(IMAGE_FFMPEG_BASE) sh -euc '\
		sh /src/docker/apt-install.sh ffmpeg make >/dev/null; \
		pip install --no-cache-dir --root-user-action=ignore --require-hashes -r /src/docker/uv-requirements.txt >/dev/null; \
		mkdir /work; \
		tar -C /src --exclude=./.git --exclude=./.venv --exclude=./.venv-acestep --exclude="*/node_modules" \
			--exclude=./node_modules -cf - . | tar -C /work -xf -; \
		cd /work; \
		ffmpeg -hide_banner -version | head -n 1; \
		sh docker/check-ffmpeg.sh; \
		uv sync --extra dev --locked --quiet; \
		make test-container-crop test-integration-audio-mixing'

test-integration-audio:  ## Run ONLY audio ML tests (~2min, needs demucs/acestep packages)
	uv run pytest tests/integration/audio/ $(INTEGRATION_PARALLEL) -v -s -m integration --log-cli-level=INFO --tb=short \
		--cov=src/immich_memories --cov-branch --cov-report=xml:tests/audio-coverage.xml --cov-fail-under=0 \
		--junitxml=tests/audio-junit.xml

test-integration-titles:  ## Run ONLY title screen pixel tests (~30s, FFmpeg only)
	uv run pytest tests/integration/titles/ $(INTEGRATION_PARALLEL) -v -s -m integration --log-cli-level=INFO --tb=short \
		--cov=src/immich_memories --cov-branch --cov-report=xml:tests/titles-coverage.xml --cov-fail-under=0 \
		--junitxml=tests/titles-junit.xml

# Feature tests: each advertised feature checked on the CC0 fixture library through the real
# CLI, rendered with real FFmpeg, against the hermetic fake Immich (tests/integration/features/).
# Every child run gets its own sealed HOME. FEATURE_ARGS narrows a run, e.g. FEATURE_ARGS="-k report".
# The tests run on FEATURE_WORKERS xdist workers (4, CI takes 2; 0 runs them in this
# process). Each worker starts its own fake Immich and homes, so workers share no state.
# --dist loadfile keeps a file's tests on one worker, so a module-scoped render runs once.
# --no-loadscope-reorder starts the files in the order given, longest first; xdist would start
# those with the most tests first, and a long film test begun late holds up the whole job.
# FEATURE_SHARD=i/N runs the i-th of N slices of the files (scripts/shard_tests.py), as CI's
# feature jobs do; unset runs them all.
FEATURE_WORKERS ?= 4
FEATURE_JUNIT ?= tests/features-junit.xml
FEATURE_SHARD ?=
.PHONY: test-features feature-check
test-features:  ## Feature tests on the fixture library, real CLI and FFmpeg (no Immich needed)
	files=$$(python3 scripts/shard_tests.py pick features "$(FEATURE_SHARD)" tests/integration/features/test_*.py) && \
	uv run pytest $$files -v -m integration --tb=short -p no:cacheprovider \
		-n $(FEATURE_WORKERS) --dist loadfile --no-loadscope-reorder --junitxml=$(FEATURE_JUNIT) $(FEATURE_ARGS)

# The seconds each unit, e2e and feature file took (tests/shard_durations.json), which CI's
# shards balance on. Refresh from the JUnit reports of a full `make test-cov-xml` (junit.xml),
# `make e2e` and `make test-features`; a missing report leaves its suite as it was.
.PHONY: shard-durations
shard-durations:  ## Record each unit, e2e and feature file's time from their JUnit reports
	python3 scripts/shard_tests.py record unit $(wildcard junit.xml)
	python3 scripts/shard_tests.py record e2e $(wildcard tests/e2e-junit.xml)
	python3 scripts/shard_tests.py record features $(wildcard tests/features-junit.xml)

# Every CLI command and flag, offered memory type and automation detector has a row in
# tests/features/inventory.yaml; every row has feature tests or a lane_only/gap status; gaps only fall.
feature-check:  ## Fail when an advertised feature has no feature test and no stated reason
	uv run python scripts/check_feature_inventory.py

test-intel-gpu:  ## Run the Intel GPU checks (QSV, VAAPI, Vulkan titles, libplacebo, SSIM) on a host with one
	TEST_INTEL_GPU=1 uv run pytest tests/test_intel_gpu.py -v \
		-m 'intel_gpu and not integration and not e2e and not container' \
		--log-cli-level=INFO --tb=short -p no:cacheprovider

test-integration-processing:  ## Run ONLY processing probing/runner/filter tests (~15s, FFmpeg only)
	uv run pytest tests/integration/processing/ $(INTEGRATION_PARALLEL) -v -s -m integration --log-cli-level=INFO --tb=short \
		--cov=src/immich_memories --cov-branch --cov-report=xml:tests/processing-coverage.xml --cov-fail-under=0 \
		--junitxml=tests/processing-junit.xml

# ── Real-Immich PR gate ───────────────────────────────────────────────────
# Starts a digest-pinned Immich (no machine learning) in Docker, seeds the CC0
# fixture month plus a >1000-asset paging album, and runs the small gate suite
# in tests/integration/immich_gate/. REQUIRE_IMMICH=1: an Immich that never
# answers FAILS the run, it does not skip. CI covers v2, v3.2, v3.3 and v4.
IMMICH_GATE_VERSION ?= v3
IMMICH_GATE_PORT ?= 2299
IMMICH_GATE_DIR ?= .immich-gate
IMMICH_GATE_SERVER_v2 := ghcr.io/immich-app/immich-server:v2.7.5@sha256:c15bff75068effb03f4355997d03dc7e0fc58720c2b54ad6f7f10d1bc57efaa5
IMMICH_GATE_VALKEY_v2 := docker.io/valkey/valkey:9@sha256:3b55fbaa0cd93cf0d9d961f405e4dfcc70efe325e2d84da207a0a8e6d8fde4f9
IMMICH_GATE_SERVER_v32 := ghcr.io/immich-app/immich-server:v3.2.4@sha256:d317916b28090c33eb36b308464ea391f8b7df1d850fcfea227a39ec879718c2
IMMICH_GATE_SERVER_v3 := ghcr.io/immich-app/immich-server:v3.3.3@sha256:bae7664ff3aa4c2c1fcbdcdd86b40b105643c5f861f3e6a770fc760089f25862
IMMICH_GATE_VALKEY_v3 := docker.io/valkey/valkey:9@sha256:70739f85ad2ee01a726a965584a0f94895f01b0c60b3cc8b0aeef11eaa6888cf
IMMICH_GATE_VALKEY_v32 := $(IMMICH_GATE_VALKEY_v3)
IMMICH_GATE_SERVER_v4 := ghcr.io/immich-app/immich-server:v4.0.0@sha256:88829492f94adbfd74200408039fb0be870ebeff1c374976a55a8bfdc7f90ed0
IMMICH_GATE_VALKEY_v4 := $(IMMICH_GATE_VALKEY_v3)
# Immich's newest release candidate, when one is ahead of its newest release: no pin here,
# `make test-immich-gate-rc` resolves it (scripts/immich_latest_rc.py) and passes it in.
IMMICH_GATE_SERVER_rc ?=
IMMICH_GATE_VALKEY_rc := $(IMMICH_GATE_VALKEY_v4)
# Native identity gates: stable 3.2, 3.3 final, 3.4 (local only) and 4.
IMMICH_GATE_SERVER_v32-sharing := ghcr.io/immich-app/immich-server:v3.2.4@sha256:d317916b28090c33eb36b308464ea391f8b7df1d850fcfea227a39ec879718c2
IMMICH_GATE_SERVER_v33-sharing := $(IMMICH_GATE_SERVER_v3)
IMMICH_GATE_SERVER_v34-sharing := ghcr.io/immich-app/immich-server:v3.4.3@sha256:28d427a66d98fd2812211fb596639eab213d3450472b458601cf8de8d2e81440
IMMICH_GATE_SERVER_v4-sharing := $(IMMICH_GATE_SERVER_v4)
IMMICH_GATE_VALKEY_v32-sharing := valkey/valkey:9@sha256:418652cfb58ef879d4978c33553735d7147016032d5aefaa14c828e611eb9dfd
IMMICH_GATE_VALKEY_v33-sharing := $(IMMICH_GATE_VALKEY_v3)
IMMICH_GATE_VALKEY_v34-sharing := $(IMMICH_GATE_VALKEY_v3)
IMMICH_GATE_VALKEY_v4-sharing := $(IMMICH_GATE_VALKEY_v4)
IMMICH_GATE_SERVER_rc-sharing = $(IMMICH_GATE_SERVER_rc)
IMMICH_GATE_VALKEY_rc-sharing := $(IMMICH_GATE_VALKEY_rc)
IMMICH_GATE_PROJECT ?= immich-gate-$(IMMICH_GATE_VERSION)
IMMICH_GATE_COMPOSE = IMMICH_GATE_SERVER_IMAGE=$(IMMICH_GATE_SERVER_$(IMMICH_GATE_VERSION)) \
	IMMICH_GATE_VALKEY_IMAGE=$(IMMICH_GATE_VALKEY_$(IMMICH_GATE_VERSION)) \
	IMMICH_GATE_PORT=$(IMMICH_GATE_PORT) \
	docker compose -f tests/integration/immich_gate/docker-compose.yml -p $(IMMICH_GATE_PROJECT)

IMMICH_GATE_IMAGES_TAR ?= $(IMMICH_GATE_DIR)/images/$(IMMICH_GATE_VERSION).tar

.PHONY: test-immich-gate immich-gate-up immich-gate-down immich-gate-logs immich-gate-pull \
	immich-gate-images immich-gate-cache-key immich-gate-fetch immich-gate-save
immich-gate-pull:  ## Pull the pinned images for IMMICH_GATE_VERSION (v2|v32|v3|v4)
	@test -n "$(IMMICH_GATE_SERVER_$(IMMICH_GATE_VERSION))" || { echo "IMMICH_GATE_VERSION must be v2, v32, v3 or v4 (or rc with IMMICH_GATE_SERVER_rc set)"; exit 2; }
	$(IMMICH_GATE_COMPOSE) pull --quiet

# docker load into the classic image store drops the registry digest, so a loaded
# `name:tag@sha256:...` ref would not resolve and compose would pull again. The containerd
# store keeps the digest through save/load. For a CI runner: it restarts the Docker daemon.
.PHONY: docker-containerd-store
docker-containerd-store:  ## Switch this host's Docker to the containerd image store (CI runners; restarts dockerd)
	@[ "$$(uname)" = Linux ] || { echo "docker-containerd-store edits /etc/docker: Linux CI runners only"; exit 2; }
	@if docker info -f '{{json .DriverStatus}}' | grep -q io.containerd.snapshotter; then \
		echo "already on the containerd image store"; \
	else \
		conf=/etc/docker/daemon.json; \
		{ sudo cat "$$conf" 2>/dev/null || echo '{}'; } \
			| jq '.features["containerd-snapshotter"] = true' | sudo tee "$$conf.new" >/dev/null; \
		sudo mv "$$conf.new" "$$conf"; \
		sudo systemctl restart docker; \
	fi
	@docker info -f 'docker {{.ServerVersion}}, storage {{.Driver}}'

# The Immich stack's images and the throwaway postgres:16 the PostgreSQL legs and the native
# sharing gate start: one tarball holds everything a leg runs, so no leg pulls on a warm cache.
immich-gate-images:  ## Print the pinned image refs for IMMICH_GATE_VERSION, one per line
	@test -n "$(IMMICH_GATE_SERVER_$(IMMICH_GATE_VERSION))" || { echo "IMMICH_GATE_VERSION must be v2, v32, v3 or v4 (or rc with IMMICH_GATE_SERVER_rc set)"; exit 2; }
	@{ $(IMMICH_GATE_COMPOSE) config --images; echo "$(STORE_TEST_POSTGRES_IMAGE)"; } | sort -u

# The Actions cache key of IMMICH_GATE_VERSION's tarball: the exact refs and the scripts that
# write and read it. Not the workflow file, whose every action bump used to start every cache cold.
immich-gate-cache-key:  ## Print the Actions cache key of IMMICH_GATE_VERSION's image tarball
	@refs=$$($(MAKE) -s --no-print-directory immich-gate-images) && \
		printf 'immich-gate-images-%s-%s\n' "$(IMMICH_GATE_VERSION)" \
		"$$( { echo "$$refs"; cat scripts/immich_gate_images.sh scripts/docker_pull.sh; } | sha256sum | cut -c1-16)"

immich-gate-fetch:  ## Load the pinned images from IMMICH_GATE_IMAGES_TAR, pulling (with retries) whatever it lacks
	@scripts/immich_gate_images.sh fetch $(IMMICH_GATE_IMAGES_TAR) $$($(MAKE) -s --no-print-directory immich-gate-images)

immich-gate-save:  ## docker save the pinned images for IMMICH_GATE_VERSION into IMMICH_GATE_IMAGES_TAR
	@scripts/immich_gate_images.sh save $(IMMICH_GATE_IMAGES_TAR) $$($(MAKE) -s --no-print-directory immich-gate-images)

immich-gate-up:  ## Start a fresh gate Immich for IMMICH_GATE_VERSION; fails if it is not healthy in 5 min
	@test -n "$(IMMICH_GATE_SERVER_$(IMMICH_GATE_VERSION))" || { echo "IMMICH_GATE_VERSION must be v2, v32, v3 or v4 (or rc with IMMICH_GATE_SERVER_rc set)"; exit 2; }
	$(IMMICH_GATE_COMPOSE) down --remove-orphans
	$(IMMICH_GATE_COMPOSE) up -d --wait --wait-timeout 300

immich-gate-down:  ## Stop the gate Immich (tmpfs only: nothing is left behind)
	$(IMMICH_GATE_COMPOSE) down --remove-orphans

immich-gate-logs:
	$(IMMICH_GATE_COMPOSE) logs --no-color --timestamps

# The store backend the gate's runs use: sqlite (a file in the gate home) or postgresql
# (the server IMMICH_GATE_DATABASE_URL names, else a throwaway postgres:16 in Docker).
# The state contains disposable credentials and stays under the ignored gate directory.
NATIVE_GATE_VERSION ?= v32-sharing
NATIVE_GATE_PORT ?= 2304
NATIVE_GATE_DATABASE ?= sqlite
NATIVE_GATE_HOME = $(CURDIR)/$(IMMICH_GATE_DIR)/home-native-$(NATIVE_GATE_VERSION)-$(NATIVE_GATE_DATABASE)
NATIVE_GATE_STATE = $(CURDIR)/$(IMMICH_GATE_DIR)/$(NATIVE_GATE_VERSION)
# The worker film renders twice on a local render worker (~5 min): its own target, local only.
NATIVE_WORKER_FILM_TEST = tests/integration/native_sharing/test_native_worker_film.py
NATIVE_GATE_TESTS ?= tests/integration/native_sharing --ignore=$(NATIVE_WORKER_FILM_TEST)
.PHONY: test-native-sharing native-sharing-run test-native-sharing-worker
test-native-sharing-worker:  ## A two-owner native film rendered, then rerun, on a local render worker (NATIVE_GATE_VERSION, NATIVE_GATE_DATABASE)
	$(MAKE) --no-print-directory test-native-sharing NATIVE_GATE_TESTS=$(NATIVE_WORKER_FILM_TEST)

test-native-sharing:  ## Pinned native identities + owner reads; NATIVE_GATE_VERSION=v32-sharing|v33-sharing|v34-sharing|v4-sharing|rc-sharing
	@case "$(NATIVE_GATE_DATABASE)" in sqlite|postgresql) ;; \
		*) echo "NATIVE_GATE_DATABASE must be sqlite or postgresql"; exit 2 ;; esac
	@set -eu; \
	trap '$(MAKE) --no-print-directory immich-gate-down IMMICH_GATE_VERSION=$(NATIVE_GATE_VERSION) IMMICH_GATE_PORT=127.0.0.1:$(NATIVE_GATE_PORT)' EXIT; \
	$(MAKE) --no-print-directory immich-gate-up IMMICH_GATE_VERSION=$(NATIVE_GATE_VERSION) IMMICH_GATE_PORT=127.0.0.1:$(NATIVE_GATE_PORT); \
	uv run python -m tests.integration.native_sharing.seed --url http://127.0.0.1:$(NATIVE_GATE_PORT) \
		--state-dir $(NATIVE_GATE_STATE) --media $(IMMICH_GATE_DIR)/media \
		--database-container immich-gate-$(NATIVE_GATE_VERSION)-database-1; \
	if [ "$(NATIVE_GATE_DATABASE)" = postgresql ]; then \
		scripts/with_throwaway_postgres.sh IMMICH_SHARING_DATABASE_URL $(STORE_TEST_POSTGRES_IMAGE) -- \
			$(MAKE) --no-print-directory native-sharing-run; \
	else \
		$(MAKE) --no-print-directory native-sharing-run; \
	fi

native-sharing-run:
	@mkdir -p $(NATIVE_GATE_HOME)
	IMMICH_SHARING_STATE=$(NATIVE_GATE_STATE)/state.json uv run env HOME=$(NATIVE_GATE_HOME) \
		pytest $(NATIVE_GATE_TESTS) -m integration -v --tb=short -p no:cacheprovider \
		--junitxml=tests/native-sharing-$(NATIVE_GATE_VERSION)-$(NATIVE_GATE_DATABASE)-junit.xml

IMMICH_GATE_DATABASE ?= sqlite
IMMICH_GATE_RUN_HOME = $(CURDIR)/$(IMMICH_GATE_DIR)/home-$(IMMICH_GATE_VERSION)-$(IMMICH_GATE_DATABASE)
IMMICH_GATE_JUNIT = tests/immich-gate-$(IMMICH_GATE_VERSION)-$(IMMICH_GATE_DATABASE)-junit.xml

test-immich-gate:  ## Real Immich in Docker + CC0 fixture library + gate tests (IMMICH_GATE_VERSION=v2|v32|v3|v4, IMMICH_GATE_DATABASE=sqlite|postgresql, ~5 min)
	@case "$(IMMICH_GATE_DATABASE)" in sqlite|postgresql) ;; \
		*) echo "IMMICH_GATE_DATABASE must be sqlite or postgresql"; exit 2 ;; esac
	$(MAKE) immich-gate-up
	@status=0; \
	if [ "$(IMMICH_GATE_DATABASE)" = postgresql ]; then \
		scripts/with_throwaway_postgres.sh IMMICH_GATE_DATABASE_URL $(STORE_TEST_POSTGRES_IMAGE) -- \
			$(MAKE) --no-print-directory immich-gate-run || status=$$?; \
	else \
		IMMICH_GATE_DATABASE_URL=sqlite:///$(IMMICH_GATE_RUN_HOME)/.immich-memories/store.db \
			$(MAKE) --no-print-directory immich-gate-run || status=$$?; \
	fi; \
	if [ $$status -ne 0 ]; then \
		$(MAKE) --no-print-directory immich-gate-logs > $(IMMICH_GATE_DIR)/immich-$(IMMICH_GATE_VERSION).log 2>&1 || true; \
		echo "Immich logs: $(IMMICH_GATE_DIR)/immich-$(IMMICH_GATE_VERSION).log"; \
	fi; \
	[ -n "$(IMMICH_GATE_KEEP)" ] || $(MAKE) --no-print-directory immich-gate-down; \
	exit $$status

# The run's home is wiped every time; CI keeps this folder between runs, so whatever
# `models fetch` downloads goes here.
IMMICH_GATE_MODELS = $(CURDIR)/$(IMMICH_GATE_DIR)/models

# Seed the running gate Immich, then run the gate tests against the store named in
# IMMICH_GATE_DATABASE_URL. Called by test-immich-gate, which owns the Immich and the database.
.PHONY: immich-gate-run
immich-gate-run:
	@test -n "$$IMMICH_GATE_DATABASE_URL" || { echo "IMMICH_GATE_DATABASE_URL is not set"; exit 2; }
	@mkdir -p $(IMMICH_GATE_DIR); rm -rf $(IMMICH_GATE_RUN_HOME)
	uv run python -m tests.integration.immich_gate.seed \
		--url http://127.0.0.1:$(IMMICH_GATE_PORT) \
		--media $(IMMICH_GATE_DIR)/media --home $(IMMICH_GATE_RUN_HOME)
	uv run env HOME=$(IMMICH_GATE_RUN_HOME) IMMICH_MEMORIES_DATABASE_URL=$$IMMICH_GATE_DATABASE_URL \
		IMMICH_MEMORIES_MUSIC_DIR=$(IMMICH_GATE_MODELS)/music-v5 \
		immich-memories models fetch
	REQUIRE_IMMICH=1 IMMICH_GATE_VERSION=$(IMMICH_GATE_VERSION) \
		IMMICH_GATE_SERVER_IMAGE=$(IMMICH_GATE_SERVER_$(IMMICH_GATE_VERSION)) \
		uv run env HOME=$(IMMICH_GATE_RUN_HOME) IMMICH_MEMORIES_MUSIC_DIR=$(IMMICH_GATE_MODELS)/music-v5 \
		pytest tests/integration/immich_gate/ -v -m integration --tb=short -p no:cacheprovider \
		--junitxml=$(IMMICH_GATE_JUNIT)

# Both gates again on Immich's newest release candidate, so the next Immich is known to work
# before its release day. Nothing to test (no candidate ahead of the newest release) passes.
# IMMICH_GATE_SERVER_rc=<image@digest> skips the lookup; CI resolves once and passes it.
.PHONY: test-immich-gate-rc
test-immich-gate-rc:  ## The gate and the native-sharing gate on Immich's newest release candidate (IMMICH_GATE_DATABASE=sqlite|postgresql)
	@ref="$(IMMICH_GATE_SERVER_rc)"; \
	[ -n "$$ref" ] || ref=$$(python3 scripts/immich_latest_rc.py) || exit $$?; \
	if [ -z "$$ref" ]; then echo "No Immich release candidate is ahead of the newest release: nothing to test"; exit 0; fi; \
	echo "Immich release candidate: $$ref"; \
	status=0; \
	$(MAKE) --no-print-directory test-immich-gate IMMICH_GATE_VERSION=rc IMMICH_GATE_SERVER_rc=$$ref \
		IMMICH_GATE_DATABASE=$(IMMICH_GATE_DATABASE) || status=1; \
	$(MAKE) --no-print-directory test-native-sharing NATIVE_GATE_VERSION=rc-sharing IMMICH_GATE_SERVER_rc=$$ref \
		NATIVE_GATE_DATABASE=$(IMMICH_GATE_DATABASE) || status=1; \
	exit $$status

# ── The feature tests against a real Immich ─────────────────────────────
# The whole feature suite again, against a real Immich (the gate's pinned images, its own
# compose project and port) seeded with the files the fake Immich serves
# (tests/integration/features/real_seed.py). Tests only the fake can drive skip with their
# reason (`fake_immich_only`); test_fake_matches_real.py runs only here. CI runs v2 and v3.
FEATURE_IMMICH_PORT ?= 2306
FEATURE_IMMICH_ROOT = $(CURDIR)/$(IMMICH_GATE_DIR)/features-$(IMMICH_GATE_VERSION)
FEATURE_IMMICH_STACK = IMMICH_GATE_PROJECT=immich-features-$(IMMICH_GATE_VERSION) \
	IMMICH_GATE_PORT=127.0.0.1:$(FEATURE_IMMICH_PORT)
.PHONY: test-features-real-immich
test-features-real-immich: web-client-present  ## Feature tests against a real Immich in Docker seeded with the fixture library (IMMICH_GATE_VERSION=v2|v32|v3)
	@status=0; \
	$(MAKE) --no-print-directory immich-gate-up $(FEATURE_IMMICH_STACK) || status=$$?; \
	if [ $$status -eq 0 ]; then \
		uv run python -m tests.integration.features.real_seed \
			--url http://127.0.0.1:$(FEATURE_IMMICH_PORT) --root $(FEATURE_IMMICH_ROOT) || status=$$?; \
	fi; \
	if [ $$status -eq 0 ]; then \
		FEATURE_IMMICH_STATE=$(FEATURE_IMMICH_ROOT)/state.json $(MAKE) --no-print-directory test-features \
			FEATURE_JUNIT=tests/features-real-immich-$(IMMICH_GATE_VERSION)-junit.xml || status=$$?; \
	fi; \
	if [ $$status -ne 0 ]; then \
		mkdir -p $(IMMICH_GATE_DIR); \
		$(MAKE) --no-print-directory immich-gate-logs $(FEATURE_IMMICH_STACK) \
			> $(IMMICH_GATE_DIR)/immich-features-$(IMMICH_GATE_VERSION).log 2>&1 || true; \
		echo "Immich logs: $(IMMICH_GATE_DIR)/immich-features-$(IMMICH_GATE_VERSION).log"; \
	fi; \
	[ -n "$(IMMICH_GATE_KEEP)" ] || $(MAKE) --no-print-directory immich-gate-down $(FEATURE_IMMICH_STACK); \
	exit $$status

test-integration:  ## Run ALL integration tests per-suite (requires FFmpeg/Immich), saves per-suite coverage XMLs
	$(MAKE) test-integration-auth
	$(MAKE) test-integration-assembly
	$(MAKE) test-integration-audio-mixing
	$(MAKE) test-integration-processing
	$(if $(INTEGRATION_SKIP_FEATURES),@echo "feature tests skipped: CI runs them in their own jobs",$(MAKE) test-features)
	$(MAKE) test-integration-titles
	$(MAKE) test-integration-photos
	$(MAKE) test-integration-pipeline
	$(MAKE) test-integration-live-photos
	@# CLI tests excluded — they re-run the full pipeline, which is
	@# already covered by test-integration-pipeline. Run separately: make test-integration-cli
	@# Merge per-suite JUnit XMLs into one (no re-run needed)
	@python3 scripts/merge_junit_xml.py tests/integration-junit.xml \
		tests/auth-junit.xml tests/assembly-junit.xml tests/processing-junit.xml tests/titles-junit.xml tests/photos-junit.xml \
		tests/pipeline-junit.xml tests/live-photos-junit.xml tests/audio-junit.xml 2>/dev/null || true
	@echo ""
	@echo "═══════════════════════════════════════════════════"
	@echo "  INTEGRATION TEST PERFORMANCE REPORT"
	@echo "═══════════════════════════════════════════════════"
	@python3 -c "\
	import xml.etree.ElementTree as ET; \
	root = ET.parse('tests/integration-junit.xml').getroot(); \
	suite = root.find('.//testsuite'); \
	total = float(suite.get('time', 0)); \
	tests = suite.findall('testcase'); \
	tests.sort(key=lambda t: float(t.get('time', 0)), reverse=True); \
	print(f'  Total: {total:.0f}s ({total/60:.1f} min)'); \
	print(f'  Tests: {len(tests)}'); \
	print(''); \
	print('  Slowest tests:'); \
	[print(f'    {float(t.get(\"time\",0)):>7.1f}s  {t.get(\"name\")}') for t in tests[:5]]; \
	print(''); \
	print('  All tests:'); \
	[print(f'    {float(t.get(\"time\",0)):>7.1f}s  {t.get(\"classname\").split(\".\")[-1]}::{t.get(\"name\")}') for t in tests]; \
	print('═══════════════════════════════════════════════════')"

# ===============================================================# E2E Tests (Playwright)
# ===============================================================
playwright-install:  ## Install Playwright browsers for E2E tests
	uv run playwright install chromium

# E2E_ARGS narrows a run, e.g. E2E_ARGS="-k test_web_features". The files run on E2E_WORKERS
# xdist workers, a whole file per worker; each worker starts its own fake Immich and servers.
# E2E_SHARD=i/N runs the i-th of N slices of the files (scripts/shard_tests.py), as CI's
# launch-check jobs do; unset runs them all.
E2E_WORKERS ?= $(TEST_WORKERS)
E2E_SHARD ?=
e2e: web-client-present  ## Run required fake-service contracts and real hermetic browser render
	files=$$(python3 scripts/shard_tests.py pick e2e "$(E2E_SHARD)" tests/e2e/test_fake_immich.py tests/e2e/test_launch_smoke.py \
		tests/e2e/test_memory_page.py tests/e2e/test_picture_decisions.py tests/e2e/test_sharing_levels.py \
		tests/e2e/test_web_client.py tests/e2e/test_cut_editor.py tests/e2e/test_cut_album.py tests/e2e/test_job_errors.py tests/e2e/test_keep_intermediates.py \
		tests/e2e/test_people_page.py tests/e2e/test_people_owner_and_links.py tests/e2e/test_people_accounts_and_groups.py tests/e2e/test_people_family_tree.py tests/e2e/test_settings_and_people_in_french.py tests/e2e/test_phone_width.py tests/e2e/test_automation_pages.py tests/e2e/test_ui_languages.py tests/e2e/test_web_features.py tests/e2e/test_generated_login.py tests/e2e/test_music_preview.py tests/e2e/test_update_check.py tests/e2e/test_first_run_connection.py tests/e2e/test_unfinished_period.py tests/e2e/test_survey_banner.py tests/e2e/test_track_files.py) && \
	uv run pytest $$files -v \
		-m "e2e and not visual" --log-cli-level=INFO --tb=short -n $(E2E_WORKERS) --dist loadfile \
		--junitxml=tests/e2e-junit.xml $(E2E_ARGS)

# `not demo` because the demo clip renders a second video into the same session
# workspace, and the launch smoke asserts on exactly what is in there.
e2e-full:  ## Run ALL E2E tests including full generation pipeline (~10min)
	uv run pytest tests/e2e/ -v -m "e2e and not demo" --log-cli-level=INFO --tb=short \
		--junitxml=tests/e2e-junit.xml

contact-sheets:  ## Render contact sheets for a sweep of memories (SPEC=path OUT=dir)
	@test -n "$(SPEC)" || (echo "SPEC=path/to/spec.json required — see examples/sweep-spec.example.json"; exit 1)
	uv run python scripts/sweep_contact_sheets.py --spec "$(SPEC)" --out "$(or $(OUT),output/contact-sheets)"

# The screenshots replay the recorded real run of the month (tests/e2e/fixtures/recordings).
DEMO_RECORDING ?= monthly_highlights

screenshots: web-client-present  ## Capture UI screenshots in light + dark mode (coverage from server subprocess)
	IMMICH_E2E_RECORDING=$(DEMO_RECORDING) uv run pytest tests/e2e/test_screenshots.py -v -m visual --log-cli-level=INFO --tb=short \
		--junitxml=tests/e2e-junit.xml

test-cov:
	uv run pytest $(PYTEST_WORKERS) $(COVERAGE_FLAGS) --cov-report=html --cov-report=term-missing
	@echo "Coverage report: htmlcov/index.html"

# TEST_SHARD=i/N runs the i-th of N slices of the test files (scripts/shard_tests.py), as CI's
# unit jobs do. pytest still walks tests/ and skips the files the slice leaves out
# (--shard-files, tests/shard_files.py): five hundred file arguments made collection five
# times slower. A slice covers only part of the code, so it leaves the coverage floor to
# `make coverage-combine`, which checks it on every slice's data together.
TEST_SHARD ?=
# Measuring coverage makes the tests that compute layouts three times slower, so CI's cells whose
# data nobody reads run `test-junit`.
test-junit: COVERAGE_FLAGS :=
test-cov-xml test-junit:  ## Run tests with XML coverage + JUnit results (for CI upload); test-junit without the coverage
	shard=""; \
	if [ -n "$(TEST_SHARD)" ]; then \
		listing=$$(mktemp "$${TMPDIR:-/tmp}/test-shard.XXXXXX") || exit 1; \
		python3 scripts/shard_tests.py pick unit "$(TEST_SHARD)" $$(find tests -type f -name 'test_*.py') > "$$listing" || exit 1; \
		shard="--shard-files=$$listing --cov-fail-under=0"; \
	fi; \
	uv run pytest $$shard $(PYTEST_WORKERS) $(if $(COVERAGE_FLAGS),$(COVERAGE_FLAGS) --cov-report=xml) --junitxml=junit.xml -o junit_family=legacy -v

# The unit shards' coverage data (.coverage.* files in COVERAGE_DATA) as one: the floor
# (fail_under) checked on the whole suite, and coverage.xml for diff-cover and Codecov.
COVERAGE_DATA ?= coverage-data
.PHONY: coverage-combine
coverage-combine:  ## Combine the unit shards' coverage data, check the floor, write coverage.xml
	uv run coverage combine --keep $(COVERAGE_DATA)
	uv run coverage xml -o coverage.xml
	uv run coverage report --format=total

test-fast:
	uv run pytest $(PYTEST_WORKERS) -v -m "not slow and not integration and not e2e and not container"

test-watch:
	uv run pytest-watch -- -v

# Run specific test file
test-one:  ## Run one test file or node id: make test-one T=tests/test_foo.py
	uv run pytest $(T) -v

test-scoring:
	uv run pytest tests/test_scoring.py -v

# ===============================================================# Code Quality
# ===============================================================
# Every Python tree the gates cover. The inference service ships as its own
# image and is its own top-level package, so naming it once here is what keeps
# it inside the same lint, type, complexity and dead-code gates as the app.
SERVICE_TREES := services/inference
SERVICE_PACKAGES := services/inference/immich_memories_inference
COVERAGE_FLAGS := --cov=src/immich_memories --cov=$(SERVICE_PACKAGES) --cov-branch

lint: workflow-guard
	uv run ruff check src tests $(SERVICE_TREES)

# The mirror push to the private GPU repo carries every workflow with it, and
# private repos bill minutes: every job outside integration.yml must skip there.
workflow-guard:  ## Fail when a workflow job lacks the public-repo guard
	uv run python scripts/check_workflow_repo_guard.py

lint-fix:
	uv run ruff check --fix src tests $(SERVICE_TREES)

format:
	uv run ruff format src tests $(SERVICE_TREES)

format-check:
	uv run ruff format --check src tests $(SERVICE_TREES)

typecheck:
	uv run mypy src/immich_memories $(SERVICE_PACKAGES)

# File length gate: 800 soft (warning), 1000 hard (error)
SOFT_LINES := 800
HARD_LINES := 1000
file-length:
	@FAILED=0; \
	for f in $$(find src/ $(SERVICE_TREES) -name '*.py'); do \
		count=$$(wc -l < "$$f"); \
		if [ "$$count" -gt $(HARD_LINES) ]; then \
			echo "ERROR: $$f has $$count lines (hard limit $(HARD_LINES))"; \
			FAILED=1; \
		elif [ "$$count" -gt $(SOFT_LINES) ]; then \
			echo "WARN:  $$f has $$count lines (soft limit $(SOFT_LINES) — consider splitting)"; \
		fi; \
	done; \
	if [ "$$FAILED" -eq 1 ]; then \
		echo ""; \
		echo "Files exceeding $(HARD_LINES) lines MUST be split."; \
		echo "Files over $(SOFT_LINES) lines SHOULD be split when practical."; \
		exit 1; \
	fi; \
	echo "All files under $(HARD_LINES) lines (hard limit)."

# Cyclomatic complexity gate (Xenon grade C)
complexity:
	cd /tmp && uvx xenon --max-absolute C --max-modules D --max-average C \
		$(CURDIR)/src/ $(addprefix $(CURDIR)/,$(SERVICE_PACKAGES))

# Dead code detection
dead-code:
	# 60, not 90: at 90 vulture only reports unused imports and found nothing,
	# while eight genuinely dead functions sat in src/ kept alive by their own
	# tests. The whitelist freezes what was already there; anything new fails.
	# --ignore-decorators names the registration mechanisms vulture cannot follow,
	# each of which makes a definition reachable without any source line calling it
	# by name. Told once here, they stop producing whitelist lines forever:
	#   @register_preset          puts the function in a preset dict
	#   @*.command / @*.group     Click registers the callback on a group
	#   @router.get/post/put/delete, @app.middleware  FastAPI/Starlette register the route
	#   @field_validator, @model_validator, @field_serializer
	#                             pydantic runs these off the schema, never by name
	# --ignore-names model_config: pydantic reads the ConfigDict class attribute
	# off the model; nothing in src/ is meant to name it. down_revision,
	# branch_labels, depends_on: Alembic reads them off every revision module it
	# loads by path from db/migrations/versions/.
	# --exclude web/schemas.py, web/brief.py: the /api/v1 contract, read by the Svelte client across
	# JSON (and the brief's flags by name), which vulture cannot follow; `make web-check` and the
	# brief's Click-tree parity test hold them instead.
	uvx vulture src/ $(SERVICE_TREES) vulture-whitelist.py --min-confidence 60 \
		--exclude "src/immich_memories/web/schemas.py,src/immich_memories/web/brief.py" \
		--ignore-names "model_config,down_revision,branch_labels,depends_on" \
		--ignore-decorators "@register_preset,@*.command,@*.group,@ui.page,@LocalizedPage,@app.middleware,@app.get,@app.post,@router.get,@router.post,@router.put,@router.delete,@field_validator,@model_validator,@field_serializer"

# Security lint (Bandit)
security-lint:
	uvx bandit -r src/ $(SERVICE_TREES) --severity-level high -q

# Bandit with JSON report and HIGH severity gate (for CI)
bandit-ci:
	@uvx bandit -r src/ $(SERVICE_TREES) --severity-level medium -f json -o bandit-report.json || true
	@python3 -c "import json,sys; r=json.load(open('bandit-report.json')); \
	high=[i for i in r['results'] if i['issue_severity']=='HIGH']; \
	[print(f\"  {i['filename']}:{i['line_number']} [{i['test_id']}] {i['issue_text']}\") for i in high]; \
	sys.exit(len(high))"

# Editorial parity: replay the reference routes warm through the public CLI with the
# model providers blocked; needs the owner's library, store and reference file, so it is
# a post-slice check and deliberately not part of `make ci`.
parity:  ## Replay reference editorial routes warm; fail on provider calls or changed carriers
	uv run python scripts/replay_editorial_routes.py --reference $${PARITY_REFERENCE:-~/.immich-memories-matrix/story-first-reference.private.json} $(PARITY_ARGS)

# Private terms gate: the denylist itself lives outside the repo (see
# scripts/private_terms_gate.py), so this only ever scans -- it never commits
# or prints the terms it matches against.
.PHONY: research-data-check privacy-range
research-data-check:  ## Validate tracked research aggregates without a private denylist
	uv run python scripts/private_terms_gate.py --research-data

privacy-range:  ## Check PR research history and optional private terms (PRIVATE_TERMS_RANGE)
	@test -n "$$PRIVATE_TERMS_RANGE"
	uv run python scripts/private_terms_gate.py --terms-env PRIVATE_TERMS --range "$$PRIVATE_TERMS_RANGE"

privacy-gate:  ## Scan the staged diff for private terms (denylist lives outside the repo)
	uv run python scripts/private_terms_gate.py --staged

.PHONY: secret-scan
secret-scan:  ## Scan all commits since the latest release, for PRs and release dispatches alike
	@set -eu; \
	PREV_TAG=$$(git tag --list 'v[0-9]*' --sort=-version:refname | head -1); \
	SCAN_RANGE=$${PREV_TAG:+$$PREV_TAG..}HEAD; \
	echo "Secret scan range: $$SCAN_RANGE"; \
	gitleaks git --redact --log-opts="$$SCAN_RANGE"

# Commit message lint (Commitizen conventional commits)
commitlint:
	uvx --from commitizen cz check --rev-range $${COMMIT_RANGE:-HEAD~1..HEAD}

# Cognitive complexity (complements cyclomatic complexity)
# complexipy lists every function over 15; scripts/complexity_watermark.py compares that list
# with complexity-watermark.json, keyed by file and function name with no line numbers, so an
# edit above a listed function changes nothing (#1550). A new or worse function fails and
# writes nothing; a passing run that improved one tightens the file.
cognitive-complexity:
	@rm -f complexipy_results_*.json; \
	uvx complexipy==5.2.0 src/ $(SERVICE_TREES) --max-complexity-allowed 15 \
		--snapshot-ignore --failed --output-json --quiet >/dev/null 2>&1; \
	uv run python scripts/complexity_watermark.py complexipy_results_*.json; \
	STATUS=$$?; rm -f complexipy_results_*.json; exit $$STATUS

# Code duplication detection
duplication:
	npx --yes jscpd@5.0.14 src/ $(SERVICE_TREES) --threshold 5 --min-lines 5 --min-tokens 50 --format python

# Modernization lint (cd src avoids duplicate module detection, --config-file reads ignores)
refurb:
	cd src && uv run refurb immich_memories/ --quiet --config-file ../pyproject.toml
	cd services/inference && uv run refurb immich_memories_inference/ --quiet --config-file ../../pyproject.toml

# Semgrep SAST (cross-file security analysis)
# Excludes sqlalchemy-execute-raw-query: our SQL uses ?-parameterized values,
# column names are hardcoded in code. Semgrep can't distinguish f-string placeholders from injection.
# A Mac logged in to semgrep.dev also gets its Pro rules, which CI (no token) never runs. A
# settings file of our own keeps every run on the same community rules.
SEMGREP := SEMGREP_APP_TOKEN= SEMGREP_SETTINGS_FILE=$(CURDIR)/.venv/semgrep-settings.yml \
	uvx semgrep scan --config auto --config p/python --error --severity ERROR
semgrep:
	$(SEMGREP) \
		--exclude-rule python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query \
		src/ $(SERVICE_TREES)

# Dependency hygiene (hallucinated/unused/transitive deps)
dep-check:
	uvx deptry src/

# Docstring coverage for public API

# Architectural boundary enforcement
arch-check:
	PYTHONPATH=$(SERVICE_TREES) uv run lint-imports

# No module imports another module's _private names, and nothing outside an analysis stage
# imports a module that stage keeps out of its __all__. Tests are out of scope: a test may read
# the private names of the module it tests (scripts/check_private_imports.py says why).
private-imports:
	uv run python scripts/check_private_imports.py

# The images, CI's default and .python-version name one Python (scripts/check_python_versions.py).
python-versions-check:  ## Fail when the shipped and CI Python versions disagree
	uv run python scripts/check_python_versions.py

# Diff coverage (for PRs: new code must be ≥95% covered)
diff-cover:
	uv run pytest $(PYTEST_WORKERS) $(COVERAGE_FLAGS) --cov-report=xml -q
	uvx diff-cover coverage.xml --compare-branch=origin/main --fail-under=80

# The user survey service (survey/): its own uv project, never imported by the app, so the
# gates that read src/ and SERVICE_TREES do not see it. These are its own, run by `make ci`
# and by the CI job `survey` (scripts/ci_scope.py: any path under survey/).
# Its Postgres-backed tests start a throwaway postgres:16 like the store suite does, unless
# SURVEY_TEST_DATABASE_URL names one (CI's service container does).
SURVEY_IMAGE := immich-memories-survey

.PHONY: survey-check survey-lint survey-typecheck survey-security survey-structure survey-audit survey-test survey-image
survey-check: survey-lint survey-typecheck survey-security survey-structure survey-audit survey-test  ## Run every gate and test of survey/
	@echo "Survey gates passed!"

survey-lint:  ## Ruff lint and format check on survey/
	uv run ruff check survey
	uv run ruff format --check survey

survey-typecheck:  ## mypy on survey/app, with the survey's own dependencies
	cd survey && uv run --frozen --with mypy mypy app

survey-security:  ## Bandit (no HIGH) and semgrep (no ERROR) on survey/app
	uvx bandit -r survey/app --severity-level high -q
	$(SEMGREP) survey/app

survey-structure:  ## File length (1000 lines) and Xenon grade C on survey/app
	@for f in $$(find survey/app survey/scripts -name '*.py'); do \
		count=$$(wc -l < "$$f"); \
		if [ "$$count" -gt $(HARD_LINES) ]; then echo "ERROR: $$f has $$count lines"; exit 1; fi; \
	done
	cd /tmp && uvx xenon --max-absolute C --max-modules D --max-average C $(CURDIR)/survey/app

# The same fail-closed audit as pip-audit, over the survey's own lock.
survey-audit:  ## pip-audit over survey/uv.lock
	@set -eu; \
	REQS=$$(mktemp "$${TMPDIR:-/tmp}/survey-audit.XXXXXX"); \
	trap 'rm -f "$$REQS"' EXIT; \
	uv export --project survey --frozen --no-dev --no-emit-project --no-hashes > "$$REQS"; \
	COUNT=$$(grep -c '==' "$$REQS" || true); \
	if [ "$$COUNT" -lt 5 ]; then echo "survey export produced $$COUNT pinned packages: refusing a clean audit"; exit 2; fi; \
	echo "auditing $$COUNT pinned packages"; \
	uvx pip-audit -r "$$REQS" --no-deps --disable-pip --timeout 60 --strict

survey-test:  ## Survey tests, Postgres-backed ones included (starts postgres:16 in Docker unless SURVEY_TEST_DATABASE_URL is set)
	scripts/with_throwaway_postgres.sh SURVEY_TEST_DATABASE_URL $(STORE_TEST_POSTGRES_IMAGE) -- \
		uv run --project survey pytest survey/tests -v -p no:cacheprovider

survey-image:  ## Build the survey image from survey/deploy/Dockerfile
	docker build -f survey/deploy/Dockerfile -t $(SURVEY_IMAGE):local survey

# Dependency vulnerability audit
# Fails closed: a truncated export or a crashed pip-audit must not read as a clean audit.
# The export is fully pinned, so pip-audit audits it as-is (--no-deps --disable-pip).
# Without those flags it builds a virtualenv and re-resolves all ~165 packages from
# PyPI's index on every run, and a slow index then fails the audit with nothing audited.
pip-audit:  ## Audit dev and the all extra shipped in the application image
	@set -eu; \
	REQS=$$(mktemp "$${TMPDIR:-/tmp}/pip-audit-reqs.XXXXXX"); \
	OUT=$$(mktemp "$${TMPDIR:-/tmp}/pip-audit-out.XXXXXX"); \
	trap 'rm -f "$$REQS" "$$OUT"' EXIT; \
	uv export --frozen --extra dev --extra all --no-emit-project --no-emit-package immich-memories-music --no-hashes > "$$REQS"; \
	COUNT=$$(grep -c '==' "$$REQS" || true); \
	if [ "$$COUNT" -lt 50 ]; then \
		echo "uv export produced $$COUNT pinned packages - too few to be the real dependency set, refusing to report a clean audit"; \
		exit 2; \
	fi; \
	echo "auditing $$COUNT pinned packages"; \
	set +e; uvx pip-audit -r "$$REQS" --no-deps --disable-pip --timeout 60 --strict > "$$OUT" 2>&1; AUDIT_EXIT=$$?; set -e; \
	python3 scripts/pip_audit_smart.py --audit-exit "$$AUDIT_EXIT" < "$$OUT"

# The documented installs, resolved against PyPI for the platforms they target. uv.lock only
# proves the project's own extras agree; the Apple Silicon command adds laya-mlx out of band, and
# its huggingface-hub ceiling once made that command unsatisfiable while every gate stayed green.
# The requirement is read from the source the docs and the app's messages are checked against.
# MACOSX_DEPLOYMENT_TARGET matches the oldest macOS the onnxruntime wheels support.
# On an Intel Mac: the built wheel with the extras that resolve there, started, and preflight
# naming the reduced install. CI runs it on GitHub's Intel Mac runner (ci.yml `intel-mac`).
.PHONY: intel-mac-smoke
intel-mac-smoke:  ## Install dist/'s wheel with the Intel Mac extras, run --version and preflight
	@set -eu; \
	wheel=$$(ls dist/immich_memories-*.whl | head -1); \
	work=$$(mktemp -d); mkdir -p "$$work/home"; \
	uv venv --quiet --python $(or $(PYTHON_VERSION),3.13) "$$work/venv"; \
	uv pip install --quiet --python "$$work/venv/bin/python" "$$wheel[music,auth]"; \
	if "$$work/venv/bin/python" -c 'import onnxruntime' 2>/dev/null; then \
		echo "onnxruntime installed: this is not the reduced install"; exit 1; fi; \
	"$$work/venv/bin/immich-memories" --version; \
	HOME="$$work/home" COLUMNS=240 "$$work/venv/bin/immich-memories" preflight > "$$work/preflight.txt" 2>&1 || true; \
	cat "$$work/preflight.txt"; \
	if grep -q Traceback "$$work/preflight.txt"; then echo "preflight crashed"; exit 1; fi; \
	grep -q "Intel Mac: reduced install" "$$work/preflight.txt" || { echo "no Intel Mac row"; exit 1; }; \
	grep -q "metadata only" "$$work/preflight.txt" || { echo "tier did not fall back to metadata only"; exit 1; }; \
	echo "Intel Mac reduced install: installs, starts, preflight runs"

install-resolve-check:  ## Resolve the documented installs (Mac all-mac + laya-mlx, Intel Mac music+auth, Linux all, CUDA editorial)
	@set -eu; \
	LAYA=$$(uv run --no-sync python -c 'from immich_memories.laya_checkpoints import LAYA_MLX_REQUIREMENT as r; print(r)'); \
	resolve() { platform="$$1"; shift; echo "resolving $$* for $$platform"; \
		printf '%s\n' "$$@" | MACOSX_DEPLOYMENT_TARGET=14.0 uv pip compile - --quiet --no-header \
			--python-version 3.13 --python-platform "$$platform" >/dev/null; }; \
	resolve aarch64-apple-darwin '.[all-mac]' "$$LAYA"; \
	resolve x86_64-apple-darwin '.[music,auth]'; \
	resolve x86_64-manylinux_2_28 '.[all]'; \
	resolve aarch64-manylinux_2_28 '.[all]'; \
	resolve x86_64-manylinux_2_28 '.[editorial-cuda]'; \
	echo "every documented install resolves"

.PHONY: npm-audit npm-audit-strict
npm-audit: npm-audit-reviewed-docs  ## Client and docs audits; a high advisory passes only under a dated owner review

npm-audit-strict:  ## Unfiltered high-severity client and documentation dependency audit
	cd web && npm audit --audit-level=high
	cd docs-site && npm audit --omit=dev --audit-level=high
	cd docs-site/remotion && npm audit --include=dev --audit-level=high

# Owner-approved, dated advisory review for the client and the docs; CI calls npm-audit as the
# single policy entry point. The target name predates the client review and stays for callers.
.PHONY: npm-audit-reviewed-docs
npm-audit-reviewed-docs:  ## Audit client and Remotion with dev dependencies, docs without
	@set -eu; out=$$(mktemp "$${TMPDIR:-/tmp}/npm-audit.XXXXXX"); \
	trap 'rm -f "$$out"' EXIT; \
	set +e; (cd web && npm audit --audit-level=high --json) >"$$out"; audit_exit=$$?; set -e; \
	python3 scripts/npm_docs_audit.py --reviewed --lock web/package-lock.json --audit-exit "$$audit_exit" <"$$out"; \
	set +e; (cd docs-site && npm audit --omit=dev --audit-level=high --json) >"$$out"; audit_exit=$$?; set -e; \
	python3 scripts/npm_docs_audit.py --reviewed --lock docs-site/package-lock.json --audit-exit "$$audit_exit" <"$$out"; \
	set +e; (cd docs-site/remotion && npm audit --include=dev --audit-level=high --json) >"$$out"; audit_exit=$$?; set -e; \
	python3 scripts/npm_docs_audit.py --lock docs-site/remotion/package-lock.json --audit-exit "$$audit_exit" <"$$out"

diff-cover-local:  ## Check diff-cover locally before pushing (runs tests + merges integration coverage)
	@echo "Running unit tests with coverage..."
	@uv run pytest $(PYTEST_WORKERS) $(COVERAGE_FLAGS) --cov-report=xml -q
	@$(MAKE) --no-print-directory diff-cover-report

.PHONY: diff-cover-report hook-tests test-scoped
diff-cover-report:  ## Diff coverage (>=80% on changed lines) from coverage.xml and any integration XMLs
	@echo "Checking diff coverage against main..."
	@COVERAGE_FILES="coverage.xml"; \
	for f in tests/*-coverage.xml; do \
		if [ -f "$$f" ]; then COVERAGE_FILES="$$COVERAGE_FILES $$f"; fi; \
	done; \
	uvx diff-cover $$COVERAGE_FILES --compare-branch=origin/main --fail-under=80 \
	|| (echo "" && echo "⚠️  Diff coverage below 80% on changed lines." && \
		echo "" && \
		echo "   CI runs the FFmpeg-only integration suites that cover your changed" && \
		echo "   paths automatically (make integration-coverage-for-diff), so code" && \
		echo "   reachable only through FFmpeg does not need extra work from you." && \
		echo "" && \
		echo "   To reproduce what CI will see:" && \
		echo "     make integration-coverage-for-diff && make diff-cover-local" && \
		echo "" && \
		echo "   If the uncovered lines are NOT reachable from an integration suite," && \
		echo "   add unit tests. Subprocess boundaries can be stubbed -- see" && \
		echo "   tests/test_ffmpeg_pipe.py for the pattern." && \
		exit 1)

# The pre-commit hook's tests, run with the packages CI's unit job lacks hidden
# (HOOK_CI_PARITY, tests/ci_parity.py), so importorskip skips here as it does there.
# scripts/hook_scope.py picks the unit test files the
# change can affect from a map of what each test file ran on the last green full run
# (kept in the git directory every worktree shares). A subset run first imports each
# changed source module in a fresh interpreter, then collects the whole suite (about
# 10 s), which imports every test module, so an import-time break anywhere still fails. A full run (no map yet, a change everything reads, or
# HOOK_FULL=1) records each test's coverage context and refreshes the map; that data
# runs to hundreds of MB, so it goes to a temporary directory, never the worktree (the
# Docker context test would count it). Either way,
# diff-cover then reads the coverage of the changed lines.
HOOK_SCOPE_BASE ?= origin/main
HOOK_SCOPE = uv run python scripts/hook_scope.py
hook-tests:  ## Run the unit tests this change can affect, then diff-cover (HOOK_FULL=1 runs them all)
	@export HOOK_CI_PARITY=1; \
	selection="$$($(HOOK_SCOPE) tests --base $(HOOK_SCOPE_BASE))" || exit $$?; \
	if [ "$$selection" = all ]; then \
		data=$$(mktemp -d); \
		COVERAGE_FILE="$$data/.coverage" uv run pytest $(PYTEST_WORKERS) $(COVERAGE_FLAGS) \
			--cov-context=test --cov-report=xml -q || { rm -rf "$${data:?}"; exit 1; }; \
		$(HOOK_SCOPE) record --coverage "$$data/.coverage" \
			|| echo "hook-tests: the map was not recorded; the next commit runs everything"; \
		rm -rf "$${data:?}"; \
	elif [ -n "$$selection" ]; then \
		$(HOOK_SCOPE) import-check --base $(HOOK_SCOPE_BASE) || exit $$?; \
		collected=$$(uv run pytest --collect-only -q -p no:cacheprovider 2>&1) || { \
			printf '%s\n' "$$collected" | tail -40; echo "hook-tests: the suite no longer collects"; exit 1; }; \
		uv run pytest $(PYTEST_WORKERS) $(COVERAGE_FLAGS) --cov-fail-under=0 --cov-report=xml -q $$selection || exit $$?; \
	else \
		exit 0; \
	fi; \
	$(MAKE) --no-print-directory diff-cover-report

# The same selection without coverage, for CI's docs-only pull requests: the tests
# that read the changed pages, against HOOK_SCOPE_BASE (origin/<base branch>).
test-scoped:  ## Run only the unit tests the branch's changes can affect (HOOK_SCOPE_BASE=origin/main)
	@selection="$$($(HOOK_SCOPE) tests --base $(HOOK_SCOPE_BASE))" || exit $$?; \
	if [ "$$selection" = all ]; then \
		uv run pytest $(PYTEST_WORKERS) -q; \
	elif [ -n "$$selection" ]; then \
		uv run pytest $(PYTEST_WORKERS) -q $$selection; \
	fi

.PHONY: test-integration-render-worker
test-integration-render-worker:
	$(MAKE) -C services/render-worker coverage

# Beside this Makefile, so the target also runs with `make -f` from another checkout.
CI_SCOPE_SCRIPT := $(dir $(lastword $(MAKEFILE_LIST)))scripts/ci_scope.py
integration-coverage-for-diff:  ## Run only the local integration suites the diff touches (CI runs each as its own job)
	@SUITES=$$(python3 $(CI_SCOPE_SCRIPT) --event pull_request --base $(CI_SCOPE_BASE) --integration-suites) || exit 1; \
	if [ -z "$$SUITES" ]; then \
		echo "No FFmpeg-reachable source changed -- skipping integration coverage."; \
	else \
		echo "Changed source touches: $$SUITES"; \
		for s in $$SUITES; do \
			echo "Running integration suite: $$s"; \
			$(MAKE) test-integration-$$s || exit 1; \
		done; \
	fi

# Which CI jobs this branch's changes can break. CI's `changes` job runs it and
# every job reads the answer in its `if:`; locally it shows what a push would run.
CI_SCOPE_EVENT ?= pull_request
CI_SCOPE_BASE ?= origin/main
ci-scope:  ## Print which CI jobs this branch's changes run (CI_SCOPE_BASE=origin/main)
	python3 scripts/ci_scope.py --event $(CI_SCOPE_EVENT) --base $(CI_SCOPE_BASE)

# Diff coverage for PRs. CI runs integration-coverage-for-diff first, so the
# FFmpeg-only suites covering the changed paths have written their XMLs here.
# tests/*-coverage.xml is gitignored and can never arrive from a contributor's
# machine, which is why CI produces it rather than asking them to commit it.
diff-cover-ci:
	@SRC_CHANGED=$$(git diff --numstat origin/main...HEAD -- '*.py' 2>/dev/null | grep '^' | grep -v 'tests/' | awk '{s+=$$1+$$2} END {print s+0}'); \
	echo "Changed source lines (excl tests): $${SRC_CHANGED}"; \
	if [ "$${SRC_CHANGED}" -gt 1000 ]; then \
		echo "WARN: Skipping diff-cover: $${SRC_CHANGED} lines changed (>1000). Large refactor."; \
	elif [ "$${SRC_CHANGED}" -lt 10 ]; then \
		echo "WARN: Skipping diff-cover: $${SRC_CHANGED} source lines changed (<10). Too few for meaningful threshold."; \
	else \
		COVERAGE_FILES="coverage.xml"; \
		for f in tests/*-coverage.xml; do \
			if [ -f "$$f" ]; then \
				COVERAGE_FILES="$$COVERAGE_FILES $$f"; \
			fi; \
		done; \
		if [ "$$COVERAGE_FILES" != "coverage.xml" ]; then \
			echo "Merging local integration coverage with CI coverage"; \
		fi; \
		uvx diff-cover $$COVERAGE_FILES --compare-branch=origin/main --fail-under=80; \
	fi

# Build check (twine)
build-check:
	uvx twine check dist/*
	@for wheel in dist/*.whl; do \
		unzip -l "$$wheel" | grep -q "immich_memories/web/client/index.html" || { \
			echo "$$wheel has no web client"; exit 1; }; \
		unzip -l "$$wheel" | grep -q "immich_memories/web/static/fonts/inter-latin.woff2" || { \
			echo "$$wheel has no web fonts"; exit 1; }; \
	done

# Ensure dev dependencies are installed
# --inexact: an exact sync deletes anything this project does not declare, which
# silently uninstalls the ACE-Step inference stack (make install-acestep) every
# time a quality gate runs, so music generation breaks after every `make ci`.
ENSURE_DEV_COMMAND ?= uv sync --extra all --extra mac --extra dev --inexact --quiet
ensure-dev:
	@$(ENSURE_DEV_COMMAND)

# Run all checks (same as CI)
check: ensure-dev lint format-check typecheck file-length complexity test
	@echo "All checks passed!"

# One non-publishing launch gate shared by operators and pull-request CI.
launch-check: ENSURE_DEV_COMMAND = echo "Using preinstalled launch-check dependencies"
launch-check: check build build-check docs-check e2e
	@echo "Launch readiness checks passed!"

# The same gate for pull-request CI, minus everything that already has its own
# parallel job there (lint, typecheck, file-length, complexity, the test matrix,
# Build Package, docs). Repeating them made this the longest job in CI and, under
# runner starvation, it was killed around 80% of the test suite -- before ever
# reaching the hermetic browser render it exists to run. Operators keep
# `launch-check`, which has no parallel jobs to lean on.
launch-check-ci: ENSURE_DEV_COMMAND = echo "Using preinstalled launch-check dependencies"
launch-check-ci: ensure-dev e2e
	@echo "Hermetic launch check passed!"

# The same hermetic launch check with the app's store on PostgreSQL: every launch
# workspace gets its own schema in IMMICH_MEMORIES_E2E_DATABASE_URL, dropped afterwards.
# Unset, a throwaway postgres:16 starts in Docker for the run.
launch-check-ci-postgres: ENSURE_DEV_COMMAND = echo "Using preinstalled launch-check dependencies"
launch-check-ci-postgres: ensure-dev
	scripts/with_throwaway_postgres.sh IMMICH_MEMORIES_E2E_DATABASE_URL $(STORE_TEST_POSTGRES_IMAGE) -- \
		$(MAKE) --no-print-directory e2e
	@echo "Hermetic launch check (PostgreSQL) passed!"

# Full CI-equivalent pipeline (locally)
ci: ensure-dev research-data-check lint format-check typecheck file-length complexity cognitive-complexity dead-code security-lint semgrep refurb dep-check arch-check private-imports python-versions-check duplication critique docs-cli-check docs-config-check feature-check docs-brand docs-commands docs-voice notices-check compose-check web-check survey-check test
	@echo "Full CI pipeline passed!"

# Self-critique for AI code smells
critique:  ## Run self-critique checks for AI code smells
	@echo "=== AI Smell Audit ==="
	@echo "Checking for remaining mixins..."
	@MIXINS=$$(grep -rn "class.*Mixin" src/ $(SERVICE_TREES) --include="*.py" | grep -v __pycache__ | wc -l | tr -d ' '); \
	if [ "$$MIXINS" -gt 0 ]; then \
		grep -rn "class.*Mixin" src/ $(SERVICE_TREES) --include="*.py" | grep -v __pycache__; \
		echo "FAIL: $$MIXINS mixin classes found — use composition"; \
		exit 1; \
	fi
	@echo "Checking for mechanical split comments..."
	@! grep -rn "to stay within\|to keep.*under.*line\|keep files under" src/ $(SERVICE_TREES) --include="*.py" || (echo "FAIL: Fix these splits" && exit 1)
	@echo "Checking for wildcard re-exports (outside __init__)..."
	@! grep -rn "from .* import \*" src/ $(SERVICE_TREES) --include="*.py" | grep -v __init__ || (echo "WARN: Wildcard re-exports found" && exit 1)
	@echo "Checking test quality (mock ratios, mock-only assertions, excessive patches)..."
	@uv run python scripts/critique_tests.py
	@echo "Self-critique complete."

# Every hook on every file, and the whole unit suite (a commit runs only what it touches)
pre-commit:
	HOOK_FULL=1 uv run pre-commit run --all-files

# ===============================================================# Building
# ===============================================================
# A wheel carries the built client (hatch_build.py refuses one without it), so build it first.
build: web-client
	uv run python scripts/check_web_brand.py --require-bundle
	uv build

build-wheel: web-client
	uv run python scripts/check_web_brand.py --require-bundle
	uv build --wheel

# ===============================================================# Docker
# ===============================================================
DOCKER_IMAGE := immich-memories
DOCKER_TAG := latest
GIT_SHORT_SHA := $(shell git rev-parse --short HEAD)
GIT_TRACKED_CHANGES := $(shell git status --porcelain --untracked-files=no)
APP_VERSION ?= 0+g$(GIT_SHORT_SHA)$(if $(GIT_TRACKED_CHANGES),.dirty)
INSTALL_EXTRAS ?= all
VCS_REF ?= $(shell git rev-parse HEAD)
SOURCE_URL ?= https://github.com/sam-dumont/immich-memories
IMMICH_CONFIG_VOLUME ?= immich-memories-config
IMMICH_OUTPUT_VOLUME ?= immich-memories-output

docker:
	docker build \
		--build-arg APP_VERSION=$(APP_VERSION) \
		--build-arg INSTALL_EXTRAS=$(INSTALL_EXTRAS) \
		--build-arg VCS_REF=$(VCS_REF) \
		--build-arg SOURCE_URL=$(SOURCE_URL) \
		-t $(DOCKER_IMAGE):$(DOCKER_TAG) \
		-f docker/Dockerfile .

docker-run:
	docker run -it --rm \
		-p 8080:8080 \
		--mount type=volume,source=$(IMMICH_CONFIG_VOLUME),target=/home/immich/.immich-memories \
		--mount type=volume,source=$(IMMICH_OUTPUT_VOLUME),target=/app/output \
		$(DOCKER_IMAGE):$(DOCKER_TAG)

docker-shell:
	docker run -it --rm \
		--mount type=volume,source=$(IMMICH_CONFIG_VOLUME),target=/home/immich/.immich-memories \
		--mount type=volume,source=$(IMMICH_OUTPUT_VOLUME),target=/app/output \
		$(DOCKER_IMAGE):$(DOCKER_TAG) /bin/bash

# The README, docker.md and self-hosting.md all say: curl one file, compose up.
# That only works if the file resolves with nothing next to it, and an `extends:`
# pointing at docker/ broke it at parse time before any profile was considered.
# Copying it alone into an empty directory is the only way to catch that: from a
# checkout the companion file is always there and the parse always succeeds.
# The guard tests `docker compose version`, not `command -v docker`: on macOS the
# compose plugin lives under $HOME/.docker, so a gate run with a throwaway HOME
# has the docker binary and no compose subcommand.
# Every profile, because `config` drops a profiled service from its output: the
# default run is the one users take, the other two read the inference and
# captioner bodies.
compose-check:  ## Fail when docker-compose.yml needs a file that a curl of it alone does not bring
	@if ! docker compose version >/dev/null 2>&1; then \
		echo "compose-check SKIPPED: no 'docker compose' here (a skip is not a pass)"; \
	else \
		tmp=$$(mktemp -d) || exit $$?; \
		trap 'rm -rf "$$tmp"' EXIT INT TERM; \
		cp docker-compose.yml "$$tmp/docker-compose.yml"; \
		cd "$$tmp" || exit $$?; \
		export IMMICH_URL=http://immich.example:2283 IMMICH_API_KEY=compose-check; \
		docker compose config >/dev/null || { \
			echo "docker-compose.yml does not stand alone: it reads a file that a curl of the raw URL does not bring"; \
			exit 1; \
		}; \
		docker compose --profile inference config >/dev/null || { \
			echo "docker-compose.yml stands alone until the inference profile is asked for"; \
			exit 1; \
		}; \
		docker compose --profile captioner config >/dev/null || { \
			echo "docker-compose.yml stands alone until the captioner profile is asked for"; \
			exit 1; \
		}; \
		cp "$(CURDIR)/example.env" .env; \
		env -u IMMICH_URL -u IMMICH_API_KEY docker compose config >/dev/null || { \
			echo "docker-compose.yml does not parse with example.env copied beside it as .env"; \
			exit 1; \
		}; \
		echo "docker-compose.yml stands alone, all three profiles, and takes example.env as .env"; \
	fi

# ===============================================================# Cleanup
# ===============================================================
clean:
	rm -rf build/
	rm -rf dist/
	rm -rf *.egg-info/
	rm -rf src/*.egg-info/
	rm -rf .pytest_cache/
	rm -rf .mypy_cache/
	rm -rf .ruff_cache/
	rm -rf htmlcov/
	rm -rf .coverage
	find . -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true
	find . -type f -name "*.pyc" -delete 2>/dev/null || true

clean-video-cache:
	rm -rf ~/.immich-memories/cache/video-cache
	@echo "Video cache cleared"

clean-thumbnail-cache:
	rm -rf ~/.immich-memories/cache/thumbnails
	@echo "Thumbnail cache cleared"

clean-preview-cache:
	rm -rf ~/.immich-memories/cache/preview-cache
	@echo "Preview cache cleared"

clean-all-cache: clean-video-cache clean-thumbnail-cache clean-preview-cache
	@echo "All caches cleared"

clean-all: clean clean-all-cache
	rm -rf .venv/
	rm -rf uv.lock
	@echo "All artifacts removed"

# ===============================================================# Utilities
# ===============================================================
# Show project info
info:
	@echo "Project: immich-memories"
	@echo "Python: $(shell uv run python --version)"
	@echo "Location: $(shell pwd)"
	@echo ""
	@echo "Store location: ~/.immich-memories/store.db (SQLite default)"
	@echo "Config location: ~/.immich-memories/config.yaml"

# Generate version info
version:
	@uv run python -c "from immich_memories._version import __version__; print(__version__)"

# Create a new release (requires GH_TOKEN)
release:
	uv run semantic-release version
	uv run semantic-release publish

# ===============================================================# Documentation (Docusaurus)
# ===============================================================
docs-cli:
	uv run python scripts/generate_cli_docs.py

# Fail when the committed CLI reference no longer matches the Click command tree
docs-cli-check:
	@uv run python scripts/generate_cli_docs.py >/dev/null && \
	if ! git diff --quiet -- docs-site/docs/reference/cli-reference.md; then \
		echo "cli-reference.md is stale — run 'make docs-cli' and commit the result"; \
		git --no-pager diff --stat -- docs-site/docs/reference/cli-reference.md; \
		exit 1; \
	fi; \
	echo "CLI reference is up to date"

# Fail when the hand-written config reference and the pydantic schema disagree on keys
docs-config-check:
	uv run python scripts/check_config_docs.py

.PHONY: docs-brand
docs-brand:  ## Check shared product descriptions across release surfaces
	uv run python scripts/check_product_copy.py

# Fail when the docs or the README use the words and punctuation the owner's voice bans
docs-voice:  ## Voice gate: no em dashes, no chatbot words, in README.md and docs-site/docs
	uv run python scripts/docs_voice_gate.py

# THIRD_PARTY_NOTICES is generated: the hand-written sections live in THIRD_PARTY_NOTICES.in,
# the Python dependency inventory comes from uv.lock plus the installed licence metadata
notices:  ## Regenerate THIRD_PARTY_NOTICES from THIRD_PARTY_NOTICES.in and uv.lock
	uv run python scripts/generate_third_party_notices.py

notices-check:  ## Fail when THIRD_PARTY_NOTICES is stale against uv.lock
	@uv run python scripts/generate_third_party_notices.py >/dev/null && \
	if ! git diff --quiet -- THIRD_PARTY_NOTICES; then \
		echo "THIRD_PARTY_NOTICES is stale: run 'make notices' and commit the result"; \
		git --no-pager diff --stat -- THIRD_PARTY_NOTICES; \
		exit 1; \
	fi; \
	echo "THIRD_PARTY_NOTICES is up to date"

# Diagrams are Python (docs-site/diagrams/figures), rendered to committed SVGs by a pinned image:
# Graphviz moves boxes between releases, so local and CI must draw with the same one. It also lays
# out large graphs differently on arm64 and amd64, so the platform is pinned to CI's (emulated on a Mac).
# The tag is a hash of what the image is built from, so an image that exists is the right one and is
# never built twice. CI keeps it between runs as DIAGRAMS_ARCHIVE, and installs nothing to draw.
DIAGRAMS_IMAGE = immich-memories-docs-diagrams:$(shell cat docs-site/diagrams/Dockerfile docs-site/diagrams/requirements.txt | git hash-object --stdin)
DIAGRAMS_PLATFORM := linux/amd64
DIAGRAMS_ARCHIVE ?=
DIAGRAMS_RUN = docker run --rm --platform $(DIAGRAMS_PLATFORM) -u "$$(id -u):$$(id -g)" -e HOME=/tmp \
	-v "$(CURDIR)/docs-site:/site" -w /site $(DIAGRAMS_IMAGE) python diagrams/build.py

.PHONY: docs-diagrams docs-diagrams-check docs-diagrams-image
docs-diagrams-image:  ## Build the pinned diagram renderer, unless it is already here or in DIAGRAMS_ARCHIVE
	@image="$(DIAGRAMS_IMAGE)"; archive="$(DIAGRAMS_ARCHIVE)"; \
	if docker image inspect "$$image" >/dev/null 2>&1; then exit 0; fi; \
	if [ -f "$$archive" ] && docker load -q -i "$$archive" && docker image inspect "$$image" >/dev/null 2>&1; then exit 0; fi; \
	docker build --progress=plain --platform $(DIAGRAMS_PLATFORM) -t "$$image" docs-site/diagrams || exit 1; \
	if [ -n "$$archive" ]; then docker save -o "$$archive" "$$image"; fi

docs-diagrams: docs-diagrams-image  ## Render every docs diagram, light and dark, into docs-site/static/diagrams (needs Docker)
	$(DIAGRAMS_RUN)

docs-diagrams-check: docs-diagrams-image  ## Fail when a committed diagram SVG no longer matches its figure script
	$(DIAGRAMS_RUN) --check

docs-install:
	cd docs-site && npm ci

.PHONY: ui-catalogues
ui-catalogues:  ## Extract UI labels and update the per-language PO files
	uv run python scripts/update-ui-catalogues.py

.PHONY: web-install web-build web-api web-check web-client web-client-present
web-install:  ## Install the Svelte web client's pinned dependencies
	cd web && npm ci

web-api:  ## Regenerate the /api/v1 OpenAPI document and the client's TypeScript types from it
	uv run python scripts/export-web-openapi.py
	cd web && npm run -s api-types

web-build:  ## Build the Svelte web client into the Python package (served at /app)
	cd web && npm run build

web-client: web-install web-build  ## Install the client's pinned dependencies and build it

# The browser suites serve the client; build it once when a checkout does not have it yet.
web-client-present:
	@[ -f src/immich_memories/web/client/index.html ] || $(MAKE) --no-print-directory web-client

# The client is built where it ships (#1580), not committed. The OpenAPI document and the
# generated types still are, and must match the API. A fresh build proves the client builds, and
# the Immich logos in @immich/ui (trademarks, not part of its MIT grant) must never reach it.
web-check: web-install  ## Type-check the web client, check the contract and types, build it, refuse Immich logos
	cd web && npm run -s check
	@fresh=$$(mktemp -d); \
	uv run python scripts/export-web-openapi.py --out "$$fresh/openapi.json" && \
	diff -q "$$fresh/openapi.json" src/immich_memories/web/openapi.json >/dev/null || { \
		rm -rf "$$fresh"; echo "web/openapi.json is stale: run make web-api"; exit 1; }; \
	(cd web && npx openapi-typescript "$$fresh/openapi.json" -o "$$fresh/api-types.ts" >/dev/null) && \
	diff -q "$$fresh/api-types.ts" web/src/lib/api-types.ts >/dev/null || { \
		rm -rf "$$fresh"; echo "web/src/lib/api-types.ts is stale: run make web-api"; exit 1; }; \
	rm -rf "$$fresh"
	cd web && npm run -s build >/dev/null
	uv run python scripts/check_web_brand.py --require-bundle
	@echo "web client builds from web/src, matches the contract and the types; no Immich logo shipped"

docs-dev:
	cd docs-site && NO_UPDATE_NOTIFIER=1 npm start

.PHONY: docs-social-check
docs-social-check:  ## Check social image routes and rendered cards
	cd docs-site && node --import tsx --test scripts/social-preview.test.ts

docs-build: docs-social-check
	cd docs-site && NO_UPDATE_NOTIFIER=1 npm run build
	$(MAKE) --no-print-directory docs-analytics-check
	$(MAKE) --no-print-directory docs-llms-check

.PHONY: docs-llms-check
docs-llms-check:  ## Check llms.txt and the Markdown pages: links resolve, each track points into itself
	cd docs-site && node --experimental-strip-types --no-warnings --test scripts/llms-txt.test.mjs scripts/markdown-pages.test.mjs

.PHONY: docs-analytics-check
docs-analytics-check:  ## Check the built docs tracker without submitting real events
	cd docs-site && node --experimental-strip-types --test scripts/analytics.test.mjs

docs-check: docs-setup-check docs-social-check
	@log_file=$$(mktemp "$${TMPDIR:-/tmp}/docs-build.XXXXXX") || exit $$?; \
	status=0; \
	($(MAKE) --no-print-directory docs-build) >"$$log_file" 2>&1 || status=$$?; \
	cat "$$log_file"; \
	if [ "$$status" -ne 0 ]; then \
		rm -f "$$log_file"; \
		exit "$$status"; \
	fi; \
	if grep -qiE '(error|broken link)' "$$log_file"; then \
		echo "Docs build has errors — see output above"; \
		rm -f "$$log_file"; \
		exit 1; \
	fi; \
	rm -f "$$log_file"; \
	echo "Docs build passed."

demo-music:  ## Generate 12 ACE-Step candidate tracks for demo video
	uv run python scripts/generate-demo-music.py

demo-cli-run:  ## Run the CLI demo's real hermetic session in this terminal (no recording, for iteration)
	IMMICH_E2E_RECORDING=$(DEMO_RECORDING) uv run python scripts/demo-cli-hermetic.py

demo-cli:  ## Record the CLI demo via VHS → docs-site/remotion/public/cli-demo.mp4 (the Remotion CliScene plays it)
	IMMICH_E2E_RECORDING=$(DEMO_RECORDING) vhs docs-site/scripts/demo-cli.tape
	@# The docs homepage plays the same recording; the poster is a frame with a command and its output.
	cp docs-site/remotion/public/cli-demo.mp4 docs-site/static/demo/cli-demo.mp4
	@poster_second=$$(python3 -c "import re; s=open('docs-site/remotion/src/cli-timing.ts').read(); marks=[float(re.search(name+r': ([0-9.]+)',s).group(1)) for name in ('story','why')]; print(sum(marks)/2)"); \
	ffmpeg -y -loglevel error -ss "$$poster_second" -i docs-site/static/demo/cli-demo.mp4 -frames:v 1 -q:v 4 -update 1 docs-site/static/demo/cli-demo-poster.jpg
	@# The marks are wall-clock seconds; a recording that dropped frames is shorter than them.
	@python3 -c "import re,subprocess,sys; end=float(re.search(r'end: ([0-9.]+)',open('docs-site/remotion/src/cli-timing.ts').read()).group(1)); got=float(subprocess.check_output(['ffprobe','-v','error','-show_entries','format=duration','-of','csv=p=0','docs-site/remotion/public/cli-demo.mp4'])); ok=abs(got-end)<=0.03*end+1; print(f'cli-demo.mp4: {got:.1f} s against the last mark {end:.1f} s'); sys.exit(0 if ok else 'the recording dropped frames: run make demo-cli again on an idle machine')"

demo-output:  ## Cut the demo's output clip + poster on the hermetic launch
	IMMICH_E2E_RECORDING=$(DEMO_RECORDING) LC_ALL=en_US.UTF-8 LANG=en_US.UTF-8 uv run pytest tests/e2e/test_demo_assets.py::test_cut_the_demo_output_clip -v -m demo \
		--log-cli-level=INFO --tb=short

# Needs the network: the fly-over's satellite tiles come from ArcGIS World Imagery
# and the trip's name from Nominatim. Neither has an offline stand-in, and the
# test's assertion on the fly-over frame is what catches a run made without them.
demo-output-trip:  ## Cut the trip film + its map fly-over on the hermetic CLI (needs the network)
	uv run pytest tests/e2e/test_demo_assets.py::test_cut_the_trip_memory_and_its_map -v -m demo \
		--log-cli-level=INFO --tb=short

# Copies, not symlinks: hatchling skips a directory it already reached through a link, so a
# link from docs-site/ into src/ or tests/ drops the real one from the sdist and wheel (#1976).
demo-ui-install:  ## Install Remotion demo dependencies
	cd docs-site/remotion && npm ci
	rm -rf docs-site/remotion/public/fonts docs-site/remotion/public/library
	cp -R src/immich_memories/web/static/fonts docs-site/remotion/public/fonts
	cp -R tests/e2e/fixtures/library docs-site/remotion/public/library
	cp docs-site/static/img/logo.svg docs-site/remotion/public/logo.svg

.PHONY: demo-ui-check demo-ui-still
demo-ui-check:  ## Check the Remotion scene types and code
	cd docs-site/remotion && npm run lint

DEMO_THEME ?= light
DEMO_VIDEO := $(if $(filter dark,$(DEMO_THEME)),dark-demo,demo)
DEMO_HERO := $(if $(filter dark,$(DEMO_THEME)),dark-demo-hero,demo-hero)
DEMO_FRAME ?= 500
DEMO_STILL ?= /tmp/immich-memories-demo.png
demo-ui-still:  ## Render one demo frame for visual review
	cd docs-site/remotion && npx remotion still src/index.ts DemoVideo $(DEMO_STILL) --frame=$(DEMO_FRAME) --props='{"theme":"$(DEMO_THEME)"}'

demo-ui-dev: demo-ui-install  ## Start Remotion Studio for live demo preview
	cd docs-site/remotion && npm run dev

.PHONY: fixture-library
fixture-library:  ## Rebuild the demo library from Wikimedia Commons (tests/e2e/fixtures/library/sources.json; needs network)
	uv run python scripts/build_fixture_library.py

demo-fixture:  ## Export the hermetic fixture library into the Remotion demo (docs-site/remotion/src/fixture.ts)
	IMMICH_E2E_RECORDING=$(DEMO_RECORDING) uv run python scripts/export-demo-fixture.py

.PHONY: demo-soundtrack
demo-soundtrack:  ## Rebuild the demo's music from a bundled MIT-licensed acoustic track
	ffmpeg -y -loglevel error \
	  -i packages/immich-memories-music/immich_memories_music/tracks/happy/happy_acoustic_s411.opus \
	  -i packages/immich-memories-music/immich_memories_music/tracks/happy/happy_acoustic_s411.opus \
	  -i packages/immich-memories-music/immich_memories_music/tracks/happy/happy_acoustic_s411.opus \
	  -i packages/immich-memories-music/immich_memories_music/tracks/happy/happy_acoustic_s411.opus \
	  -filter_complex "[0:a][1:a]acrossfade=d=3:c1=tri:c2=tri[a];[a][2:a]acrossfade=d=3:c1=tri:c2=tri[b];[b][3:a]acrossfade=d=3:c1=tri:c2=tri,loudnorm=I=-18:TP=-2:LRA=9[music]" \
	  -map "[music]" -ar 48000 -ac 2 -c:a pcm_s16le docs-site/remotion/public/demo-music.wav

DEMO_RENDER_ARGS ?=
demo-ui: demo-ui-install demo-fixture demo-soundtrack  ## Render Remotion demo → docs-site/static/demo/demo.mp4
	@mkdir -p docs-site/static/demo
	cd docs-site/remotion && npx remotion render src/index.ts DemoVideo ../static/demo/$(DEMO_VIDEO).mp4 --props='{"theme":"$(DEMO_THEME)"}' --codec h264 --crf 18 $(DEMO_RENDER_ARGS)
	ffmpeg -y -loglevel error -ss 2.166667 -i docs-site/static/demo/$(DEMO_VIDEO).mp4 -frames:v 1 -q:v 2 -update 1 docs-site/static/demo/$(DEMO_VIDEO)-poster.jpg

# The shared Remotion timeline supplies the cuts, including the exact player-to-film handoff.
# 720 px, 10 fps, under 4 MB; review both themes after moving scenes.
demo-hero:  ## Cut the README hero GIF from the demo's shared scene timings
	DEMO_THEME=$(DEMO_THEME) node --experimental-strip-types docs-site/remotion/scripts/hero.mjs

.PHONY: llm-conformance
llm-conformance:  ## Exercise production LLM features on synthetic evidence: CONFIG=provider.yaml
	@test -n "$(CONFIG)" || { echo 'Set CONFIG to the provider YAML file'; exit 2; }
	uv run python -m immich_memories.conformance --config "$(CONFIG)" $(if $(OUTPUT),--output "$(OUTPUT)",)

.PHONY: demucs-locks
demucs-locks:  ## Refresh the Linux inference audio locks without changing Mac dependencies
	@constraints=$$(mktemp); trap 'rm -f "$$constraints"' EXIT; \
	uv export --frozen --no-dev --extra demucs --extra editorial --prune torch \
	  --no-emit-project --no-emit-package immich-memories-music --no-hashes -o "$$constraints" >/dev/null && \
	uv pip compile docker/demucs-requirements.in --constraint "$$constraints" --python-version 3.13 \
	  --python-platform linux --torch-backend cpu --generate-hashes --no-annotate --no-header \
	  -o docker/demucs-cpu-requirements.txt && \
	uv pip compile docker/demucs-requirements.in --constraint "$$constraints" --python-version 3.13 \
	  --override docker/demucs-cuda-overrides.txt \
	  --python-platform linux --torch-backend cu126 --generate-hashes --no-annotate --no-header \
	  -o docker/demucs-cuda-requirements.txt

# The locks follow docker/demucs-requirements.in and uv.lock; one edited without the other left
# `make demucs-locks` failing and the images on versions nothing asked for.
.PHONY: demucs-locks-check
ci: demucs-locks-check
demucs-locks-check:  ## Fail when the demucs locks don't match their .in and uv.lock (needs network)
	@$(MAKE) --no-print-directory demucs-locks >/dev/null || { \
		echo "make demucs-locks fails: fix docker/demucs-requirements.in against uv.lock (error above)"; exit 1; }; \
	if ! git diff --quiet -- docker/demucs-cpu-requirements.txt docker/demucs-cuda-requirements.txt; then \
		echo "The demucs locks are stale: run 'make demucs-locks' and commit the result"; \
		git --no-pager diff --stat -- docker/demucs-cpu-requirements.txt docker/demucs-cuda-requirements.txt; \
		exit 1; \
	fi; \
	echo "The demucs locks match docker/demucs-requirements.in and uv.lock"

.PHONY: benchmark-selection
benchmark-selection:  ## Synthetic cached editorial selection, no media or model requests
	PYTHONPATH=.:src uv run python scripts/benchmark_selection.py $(SELECTION_BENCH_ARGS)

.PHONY: docs-commands
docs-commands:  ## Statically check documented CLI commands and Make targets
	uv run python scripts/check_docs_commands.py

include $(dir $(lastword $(MAKEFILE_LIST)))scripts/image-maintenance.mk
.PHONY: docs-setup docs-setup-check docs-serve pin-release package-readme-check
pin-release:  ## Pin the Unraid template, Compose files, example.env and README to VERSION=X.Y.Z
	@test -n "$(VERSION)" || { echo "usage: make pin-release VERSION=X.Y.Z"; exit 1; }
	uv run python scripts/release_pin.py "$(VERSION)"

package-readme-check:  ## Check the built package's README pins VERSION=X.Y.Z (DIST=dist)
	@test -n "$(VERSION)" || { echo "usage: make package-readme-check VERSION=X.Y.Z [DIST=dist]"; exit 1; }
	uv run python scripts/check_package_readme.py "$(or $(DIST),dist)" "$(VERSION)"

pin-latest:  ## Pin the setup files to the newest published release (the pre-commit hook runs it)
	python3 scripts/release_pin.py --latest

docs-setup:  ## Refresh the builder from the shipped Compose templates
	uv run --no-project --with pyyaml==6.0.3 python scripts/sync_setup_templates.py

docs-setup-check:  ## Refuse drift between setup-builder and release templates
	uv run --no-project --with pyyaml==6.0.3 python scripts/sync_setup_templates.py --check
	cd docs-site && node --experimental-strip-types --test src/components/SetupBuilder/recipes.test.mjs

docs-serve:  ## Serve the built site locally for setup-builder browser checks
	cd docs-site && npm run serve -- --host 127.0.0.1 --port $(or $(DOCS_PORT),3000)
