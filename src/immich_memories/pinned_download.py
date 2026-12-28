"""Download one digest-pinned file: the models, the music library and the script fonts.

Kept apart from the pin tables so a build stage that only installs fonts imports nothing else.
"""

from __future__ import annotations

import hashlib
import http.client
import logging
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

from immich_memories.transient_http import TRANSIENT_STATUS

logger = logging.getLogger(__name__)

# The largest pinned artifact is the 88 MB encoder; the cap only exists so a
# wrong URL cannot fill a disk.
MAX_MODEL_BYTES = 256 * 1024 * 1024
DOWNLOAD_TIMEOUT_SECONDS = 300.0
_CHUNK_BYTES = 1024 * 1024
# Waits before each retry of a dropped connection or a "not now" answer; one entry per retry.
# About a minute in all: a busy file host has answered 503 on and off for half a minute, and
# giving up after 13 seconds of it failed an image build.
_RETRY_DELAYS: tuple[float, ...] = (1.0, 3.0, 9.0, 20.0, 30.0)
DOWNLOAD_TRIES = len(_RETRY_DELAYS) + 1

# A 403 is worth another try here, unlike one from Immich: a release's file sits behind a
# signed address that expires, and asking for the release link again gives a new one.
_RETRIED_STATUS = TRANSIENT_STATUS | {403}

_CONNECTION_ERRORS = (
    urllib.error.URLError,
    http.client.HTTPException,
    TimeoutError,
    ConnectionError,
)


def worth_another_try(error: Exception) -> bool:
    """Whether the same download may work later: a dropped connection, a 403, a 429 or a 5xx."""
    if isinstance(error, urllib.error.HTTPError):
        return error.code in _RETRIED_STATUS
    return isinstance(error, _CONNECTION_ERRORS)


def fetch_pinned_model(
    *,
    url: str,
    destination: Path,
    sha256: str,
    force: bool = False,
    max_bytes: int = MAX_MODEL_BYTES,
    mirror: str | None = None,
) -> str:
    """Put a digest-pinned file at ``destination``; return what it took.

    ``"present"`` when the file already carries the pinned digest, ``"downloaded"``
    when it was fetched. The bytes are hashed in a temporary file and only renamed
    into place once they match, so a bad download never leaves a loadable path.

    ``mirror`` is a second URL for the same bytes, asked only when ``url`` is busy, refuses
    or can't be reached. The digest is checked the same way whichever one answered.
    """
    if not force and destination.is_file() and _digest_of(destination) == sha256:
        return "present"
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(f"{destination.name}.partial")
    try:
        digest = _stream_with_retries(url, temporary, max_bytes=max_bytes, mirror=mirror)
        if digest != sha256:
            raise ValueError(
                f"{destination.name}: digest {digest[:12]} is not the pinned {sha256[:12]}"
            )
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)
    return "downloaded"


def _digest_of(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


class _HttpsOnlyRedirect(urllib.request.HTTPRedirectHandler):
    """Redirects that stay HTTP(S): urllib's default handler follows a 3xx anywhere,
    including `ftp://`; the digest still pins the content, but the fetch itself stays
    on a scheme this code chose to trust."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D102
        if urlparse(newurl).scheme not in {"http", "https"}:
            raise ValueError("pinned downloads must stay HTTP(S)")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _stream_with_retries(
    url: str, destination: Path, *, max_bytes: int, mirror: str | None = None
) -> str:
    """Stream the artifact, starting over after a dropped connection, a 403, a 429 or a 5xx.

    Each attempt rewrites `destination` from the first byte, so a half-written try is
    never hashed. A 404, a size cap or an off-HTTP(S) redirect raises at once. The mirror
    is asked before any wait: a wait only starts once both have failed.
    """
    for delay in (*_RETRY_DELAYS, None):
        try:
            return _stream_to(url, destination, max_bytes=max_bytes)
        except _CONNECTION_ERRORS as exc:
            if not worth_another_try(exc):
                raise
            name = destination.name.removesuffix(".partial")
            reason = _reason(exc)
            if mirror is not None:
                logger.warning("Download of %s failed (%s), trying its mirror", name, reason)
                try:
                    return _stream_to(mirror, destination, max_bytes=max_bytes)
                except _CONNECTION_ERRORS as mirror_exc:
                    # Whatever the mirror answers, the first host may still recover.
                    reason = f"{reason}; mirror: {_reason(mirror_exc)}"
            if delay is None:
                raise
            logger.warning("Download of %s failed (%s), retrying in %.0fs", name, reason, delay)
            time.sleep(delay)
    raise AssertionError("the last attempt returns or raises")


def _reason(exc: Exception) -> str:
    return f"HTTP {exc.code}" if isinstance(exc, urllib.error.HTTPError) else type(exc).__name__


def _stream_to(url: str, destination: Path, *, max_bytes: int) -> str:
    if urlparse(url).scheme not in {"http", "https"}:
        raise ValueError("pinned downloads must be HTTP(S)")
    digest = hashlib.sha256()
    written = 0
    opener = urllib.request.build_opener(_HttpsOnlyRedirect())
    request = urllib.request.Request(  # noqa: S310 — the scheme is checked above
        url, headers={"User-Agent": "immich-memories"}
    )
    with (
        opener.open(  # noqa: S310 — the scheme and every redirect hop are checked
            request, timeout=DOWNLOAD_TIMEOUT_SECONDS
        ) as response,
        destination.open("wb") as handle,
    ):
        while chunk := response.read(_CHUNK_BYTES):
            written += len(chunk)
            if written > max_bytes:
                raise ValueError(f"refused past {max_bytes} bytes")
            digest.update(chunk)
            handle.write(chunk)
        # A connection cut mid-file can read as a normal end; only the length tells.
        expected = response.headers.get("Content-Length")
        if expected is not None and written < int(expected):
            raise ConnectionError(f"the connection closed after {written} of {expected} bytes")
    return digest.hexdigest()
