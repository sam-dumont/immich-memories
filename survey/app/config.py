"""Settings, all from the environment. Nothing here is read from a request."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field


class ConfigError(Exception):
    """The environment asks for something unusable; the message names the variable, never a value."""


def whole_number(env: Mapping[str, str], name: str, default: int, *, low: int, high: int) -> int:
    """An integer environment variable within [low, high], or a ConfigError that names the
    variable and the allowed range and does not repeat what was written."""
    raw = env.get(name)
    if raw is None or raw == "":
        return default
    try:
        value = int(raw)
    except ValueError:
        value = None
    if value is None or not low <= value <= high:
        raise ConfigError(f"{name} must be a whole number from {low} to {high}")
    return value


@dataclass(frozen=True)
class Settings:
    database_url: str = ""
    altcha_hmac_key: str = ""
    # The proof costs the client about cost x 16^len(prefix) PBKDF2 iterations (12.8 million) and
    # the server one derivation of `cost` iterations to check it (about 0.2 ms). A low cost with
    # a long prefix keeps the work on the client and makes a bad proof cheap to refuse.
    altcha_cost: int = 3_125
    altcha_key_prefix: str = "000"
    # Short on purpose: the page asks for a challenge when the recap opens, and a solved
    # proof is single-use. Twenty minutes is plenty for a person and little for a hoarder.
    challenge_ttl_s: int = 20 * 60
    min_fill_s: float = 8.0
    max_body_bytes: int = 16 * 1024
    max_text_chars: int = 2000
    submit_burst: int = 5
    submit_per_minute: float = 2.0
    challenge_burst: int = 10
    challenge_per_minute: float = 10.0
    # Stored rows per UTC day, all clients together. Bounds the disk an attacker can fill.
    daily_cap: int = 2000
    # Stored rows per UTC day for one network block (an IPv6 /48, an IPv4 /24). In memory only,
    # reset at midnight. Makes filling the daily cap with junk cost many networks, not a few.
    daily_per_block: int = 5
    # The same for one IPv6 /32 (a whole ISP allocation: 65,536 /48s), ten times the /48 quota so
    # a large ISP's share is not starved.
    daily_per_v6_32: int = 50
    # Most the limiters track per table; the least recently used goes first, nobody is refused.
    limiter_max_entries: int = 50_000
    # A request body that takes longer than this to arrive is cut off (slow-body attacks).
    body_timeout_s: float = 10.0
    # How often spent challenges past their expiry are deleted.
    prune_interval_s: float = 300.0
    # Postgres DSN for migrations, when they need a more privileged role than the service runs as.
    migrate_database_url: str = ""
    # Run the migrations at start. Off when a separate job (python -m app.migrate) does it.
    migrate_on_start: bool = True
    # How much bigger an IPv6 /32 limiter bucket is than one client's (the /48 one is 8x).
    limiter_v6_32_scale: float = 32.0
    # Proof-of-work checks running at once (one per CPU, two at most), and how long a request
    # waits for a slot.
    pow_slots: int = field(default_factory=lambda: min(os.cpu_count() or 1, 2))
    pow_wait_s: float = 2.0
    # Where the metrics are served (app/metrics_server.py), bound to `host`. 0 starts no server:
    # for tests and embedding; from_env always gives a real port.
    host: str = "127.0.0.1"
    metrics_port: int = 0

    @classmethod
    def from_env(cls) -> Settings:
        env = os.environ
        per_block = whole_number(
            env, "SURVEY_DAILY_PER_BLOCK", cls.daily_per_block, low=1, high=100_000
        )
        return cls(
            database_url=env.get("SURVEY_DATABASE_URL", ""),
            altcha_hmac_key=env.get("SURVEY_ALTCHA_HMAC_KEY", ""),
            daily_cap=whole_number(env, "SURVEY_DAILY_CAP", cls.daily_cap, low=1, high=10_000_000),
            daily_per_block=per_block,
            daily_per_v6_32=whole_number(
                env, "SURVEY_DAILY_PER_V6_32", 10 * per_block, low=1, high=1_000_000
            ),
            host=env.get("SURVEY_HOST", "127.0.0.1"),
            metrics_port=whole_number(env, "SURVEY_METRICS_PORT", 9100, low=1, high=65_535),
            migrate_database_url=env.get("SURVEY_MIGRATE_DATABASE_URL", ""),
            migrate_on_start=env.get("SURVEY_MIGRATE_ON_START", "1") != "0",
            pow_slots=whole_number(
                env, "SURVEY_POW_SLOTS", min(os.cpu_count() or 1, 2), low=1, high=64
            ),
        )
