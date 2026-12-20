"""Process entry point: uvicorn with proxy headers off unless the operator names the proxies.

The app never parses X-Forwarded-For itself. uvicorn does, and only when the TCP peer is in
SURVEY_FORWARDED_ALLOW_IPS; it then takes the rightmost address that is not a listed proxy,
which is the one the nearest listed proxy saw and not one the client wrote.

Never expose this process to the internet directly. uvicorn has no timeout for a request that
arrives slowly, and `limit_concurrency` counts open connections, so a few hundred idle sockets
make it answer 503 to everyone (the health check included). A buffering reverse proxy that reads
the whole request header and body before passing it on, with its own read timeouts, is mandatory.
"""

from __future__ import annotations

import ipaddress
import os
import sys
from collections.abc import Mapping

import uvicorn

from app.captcha import check_hmac_key
from app.config import ConfigError, Settings, whole_number
from app.logconfig import log_config

MIN_PROXY_PREFIX = {4: 8, 6: 32}


def checked_proxies(raw: str) -> str:
    """The proxy list, or ConfigError when it would make uvicorn believe every client."""
    for item in (part.strip() for part in raw.split(",")):
        if item == "*":
            raise ConfigError("SURVEY_FORWARDED_ALLOW_IPS must list the proxies, never '*'")
        try:
            network = ipaddress.ip_network(item, strict=False)
        except ValueError:
            continue
        # Split /0s (0.0.0.0/1 + 128.0.0.0/1) cover everything too: refuse anything wider than a
        # large private range (IPv4 /8) or an ISP-sized block (IPv6 /32).
        if network.prefixlen < MIN_PROXY_PREFIX[network.version]:
            raise ConfigError(
                "SURVEY_FORWARDED_ALLOW_IPS must list the proxies: no network wider than "
                "/8 (IPv4) or /32 (IPv6)"
            )
    return raw


def build_config(env: Mapping[str, str], app: object = "app.main:app_factory") -> uvicorn.Config:
    allow = checked_proxies(env.get("SURVEY_FORWARDED_ALLOW_IPS", "").strip())
    port = whole_number(env, "SURVEY_PORT", 8000, low=1, high=65_535)
    if port == whole_number(env, "SURVEY_METRICS_PORT", 9100, low=1, high=65_535):
        raise ConfigError("SURVEY_METRICS_PORT must differ from SURVEY_PORT")
    return uvicorn.Config(
        app,  # type: ignore[arg-type]
        factory=isinstance(app, str),
        host=env.get("SURVEY_HOST", "127.0.0.1"),
        port=port,
        proxy_headers=bool(allow),
        forwarded_allow_ips=allow or None,
        access_log=False,  # the request line and client address must never be written down
        timeout_keep_alive=whole_number(env, "SURVEY_TIMEOUT_KEEP_ALIVE", 5, low=1, high=3_600),
        # Past this many requests in flight uvicorn answers 503 at once instead of queueing.
        limit_concurrency=whole_number(env, "SURVEY_LIMIT_CONCURRENCY", 200, low=1, high=100_000),
        # h11 applies this only to a header block that arrives in pieces; a fast connection hands
        # over up to 256 KB in one read and none of it is measured. The app's own bound is
        # app.headers.HeaderCap (16 KB, answered 431); the reverse proxy should hold it lower.
        h11_max_incomplete_event_size=16 * 1024,
        log_config=log_config(),
    )


def check_environment() -> None:
    """Refuse a bad setting up front, in one line that names the variable and nothing else.

    Without this the error would surface inside uvicorn's app loading as a traceback, and a
    traceback carries the value that was refused.
    """
    settings = Settings.from_env()
    if not settings.database_url:
        raise ConfigError("SURVEY_DATABASE_URL is not set: give it a postgresql:// address")
    try:
        check_hmac_key(settings.altcha_hmac_key)
    except RuntimeError as exc:  # its text names the variable and the fix, never the key
        raise ConfigError(str(exc)) from None


def main() -> None:
    try:
        config = build_config(os.environ)
        check_environment()
    except ConfigError as exc:
        sys.stderr.write(f"{exc}\n")
        raise SystemExit(2) from None
    uvicorn.Server(config).run()


if __name__ == "__main__":
    main()
