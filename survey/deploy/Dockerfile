# Build stage: uv resolves and installs the locked dependencies into /srv/.venv. It is not copied
# to the runtime image, so the final image has no package manager and no build tools.
FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7 AS build
COPY --from=ghcr.io/astral-sh/uv:0.10.12@sha256:72ab0aeb448090480ccabb99fb5f52b0dc3c71923bffb5e2e26517a1c27b7fec /uv /usr/local/bin/uv
WORKDIR /srv
ENV UV_PYTHON_DOWNLOADS=never UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# Runtime stage: same base image (the venv's interpreter path is the same), the venv, the code.
# Runs as an unprivileged user; nothing writes to disk, so it also runs with a read-only root
# filesystem and every capability dropped (docker run --read-only --cap-drop ALL).
FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7
WORKDIR /srv
COPY --from=build /srv/.venv /srv/.venv
COPY app ./app
# export_csv.py and report.py: the private results page (python -m app.results, its own container)
# and the migration's column list use them.
COPY scripts ./scripts
COPY migrations ./migrations
COPY static ./static
RUN useradd --system --uid 10001 --no-create-home survey
USER 10001
ENV PATH="/srv/.venv/bin:$PATH" SURVEY_HOST=0.0.0.0 SURVEY_PORT=8000 PYTHONDONTWRITEBYTECODE=1
# Never expose this container to the internet directly: uvicorn has no timeout for a request that
# arrives slowly, so a few hundred idle sockets lock everyone out. Put a buffering reverse proxy
# with header and body read timeouts in front, and keep the Service cluster-internal.
EXPOSE 8000
# The metrics port (SURVEY_METRICS_PORT, 9100): for the monitoring system only, never routed publicly.
EXPOSE 9100
# app.serve starts uvicorn with access logs off (the request line and client address must never
# be written down) and with proxy headers off unless SURVEY_FORWARDED_ALLOW_IPS lists the proxy.
# The migration job runs the same image: python -m app.migrate. So does the private results page,
# as a separate deployment behind a login: python -m app.results
CMD ["python", "-m", "app.serve"]
