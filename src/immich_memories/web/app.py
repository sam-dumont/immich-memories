"""Mount the web client and its API on the FastAPI app web/server.py builds."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response

from immich_memories.api.immich import ImmichAPIError, ImmichNotConfiguredError
from immich_memories.security import sanitize_error_message
from immich_memories.storage_errors import storage_failure_message
from immich_memories.tracking import report_api
from immich_memories.web import (
    connection,
    cut,
    film_feedback,
    i18n,
    job_routes,
    library,
    media,
    people_accounts,
    pool,
    render_capabilities,
    roster,
    run_album,
    run_event,
    run_label,
    run_upload,
    runs,
    session,
    settings,
    suggestions,
    survey_banner,
    telemetry,
    track_routes,
    updates,
)
from immich_memories.web.request_validation import validate_json_request

CLIENT_PREFIX = "/app"
# `make web-build` writes the SvelteKit client here. It is not committed (#1580): the release
# wheel and the Docker image build it, and a source checkout builds it with `make dev`.
BUILT_CLIENT = Path(__file__).parent / "client"
# What a source checkout shows before the client is built, instead of a bare 404.
CLIENT_NOT_BUILT = (
    "<!doctype html><meta charset=utf-8><title>Immich Memories</title>"
    "<p>The web client is not built in this checkout. Run <code>make web-build</code> "
    "(or <code>make dev</code>), then reload.</p>"
)


async def _immich_refused(_request: Request, error: Exception) -> JSONResponse:
    # Immich down or refusing is the gateway's failure, not ours: say so, without a traceback.
    return JSONResponse({"detail": sanitize_error_message(str(error))}, status_code=502)


# The Settings page saves the URL and key; until then every library read lands here.
NOT_CONNECTED = "Immich is not connected yet: save its URL and API key in Settings."


async def _immich_not_configured(_request: Request, _error: Exception) -> JSONResponse:
    # A fresh install is not a server error: no traceback, and a code the client can act on.
    return JSONResponse({"detail": NOT_CONNECTED, "code": "immich_not_configured"}, status_code=409)


async def _storage_refused(_request: Request, error: Exception) -> JSONResponse:
    message = storage_failure_message(error)
    if message is None:
        raise error
    return JSONResponse(
        {"detail": message},
        status_code=507,
    )


def mount_web(app: FastAPI, *, client_dir: Path = BUILT_CLIENT) -> None:
    """Add the /api/v1 routes and serve the client under /app."""
    app.middleware("http")(validate_json_request)
    app.include_router(runs.router)
    app.include_router(run_upload.router)
    app.include_router(run_label.router)
    app.include_router(run_album.router)
    app.include_router(run_event.router)
    # The same builder `immich-memories report` prints from, typed for the client (#1428).
    app.include_router(report_api.router)
    app.include_router(film_feedback.router)
    app.include_router(cut.router)
    from immich_memories.web import model_routes

    app.include_router(model_routes.router)
    app.include_router(job_routes.router)
    app.include_router(render_capabilities.router)
    app.include_router(track_routes.router)
    app.include_router(library.router)
    app.include_router(pool.router)
    app.include_router(suggestions.router)
    app.include_router(roster.router)
    app.include_router(people_accounts.router)
    app.include_router(settings.router)
    app.include_router(updates.router)
    app.include_router(survey_banner.router)
    app.include_router(connection.router)
    app.include_router(session.router)
    app.include_router(media.router)
    app.include_router(i18n.router)
    app.include_router(telemetry.router)
    app.add_exception_handler(ImmichAPIError, _immich_refused)
    app.add_exception_handler(ImmichNotConfiguredError, _immich_not_configured)
    app.add_exception_handler(OSError, _storage_refused)
    root = client_dir.resolve()

    async def client(path: str = "") -> Response:
        # Built assets are files; every other path is a client-side route for the app to draw.
        if path.startswith("_app/"):
            asset = (root / path).resolve()
            if asset.is_relative_to(root) and asset.is_file():
                return FileResponse(asset)
            return Response(status_code=404)
        index = root / "index.html"
        if index.is_file():
            return FileResponse(index)
        return HTMLResponse(CLIENT_NOT_BUILT, status_code=503)

    app.add_api_route(CLIENT_PREFIX, client, methods=["GET"], include_in_schema=False)
    app.add_api_route(
        f"{CLIENT_PREFIX}/{{path:path}}", client, methods=["GET"], include_in_schema=False
    )
