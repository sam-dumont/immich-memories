"""ALTCHA proof of work: signed challenges, cheap checks first, bounded expensive ones.

A submission is checked in this order, each step cheaper than the next:

1. `precheck`: parse, challenge not expired, HMAC signature valid. No key derivation.
2. the caller marks the signature as used (whether the proof then holds or not), so a bad
   proof cannot be retried and a signed challenge costs one derivation at most.
3. `prove`: the PBKDF2 derivation, in a worker thread, behind a small semaphore.

The challenge carries its issue time in the signed `data`, which is what the minimum-fill-time
check reads back once the signature has been verified.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

import altcha
from starlette.concurrency import run_in_threadpool

ALGORITHM = "PBKDF2/SHA-256"
MIN_HEX_CHARS = 64  # 32 random bytes as hex: `openssl rand -hex 32`
MIN_BASE64_CHARS = 43  # 32 random bytes as unpadded base64 / urlsafe base64
MIN_DISTINCT = {"hex": 12, "base64": 16}  # a random key has about 15.8 of 16 / 30+ of 43 distinct
MAX_SEQUENTIAL_RUN = 6  # "abcdefg", "76543210": a random key almost never has six in a row
PLACEHOLDERS = (
    "generate", "changeme", "change-me", "change_me", "placeholder", "example", "openssl",
    "your-", "your_", "secret", "password", "test-key", "default",
)  # fmt: skip


def _is_periodic(key: str) -> bool:
    """True when the key is one short block repeated (or a prefix of such a repetition)."""
    return any(key[p:] == key[:-p] for p in range(1, len(key) // 2 + 1))


def _longest_sequential_run(key: str) -> int:
    """The most characters in a row that each step one code point up, or each one down."""
    best = run = 1
    direction = 0
    for before, after in zip(key, key[1:], strict=False):
        step = ord(after) - ord(before)
        if step in (1, -1):
            run = run + 1 if step == direction else 2
            direction = step
        else:
            run, direction = 1, 0
        best = max(best, run)
    return best


def check_hmac_key(key: str) -> None:
    """Refuse a key an attacker could guess: it signs every challenge the service issues.

    Accepted: hex or base64 text carrying at least 32 random bytes, with no repeating block, no
    long ascending or descending run and enough distinct characters. Generate one with
    `openssl rand -hex 32`; anything else may be refused.
    """
    lowered = key.lower()
    if not key:
        raise RuntimeError("SURVEY_ALTCHA_HMAC_KEY is empty")
    if any(word in lowered for word in PLACEHOLDERS):
        raise RuntimeError("SURVEY_ALTCHA_HMAC_KEY is a placeholder: generate a random one")
    if re.fullmatch(r"[0-9a-fA-F]+", key):
        kind, long_enough = "hex", len(key) >= MIN_HEX_CHARS
    elif re.fullmatch(r"[A-Za-z0-9+/_-]+=*", key):
        kind, long_enough = "base64", len(key.rstrip("=")) >= MIN_BASE64_CHARS
    else:
        kind, long_enough = "other", False
    patterned = _is_periodic(key) or _longest_sequential_run(key) >= MAX_SEQUENTIAL_RUN
    if not (long_enough and len(set(key)) >= MIN_DISTINCT.get(kind, 99) and not patterned):
        raise RuntimeError(
            "SURVEY_ALTCHA_HMAC_KEY is too weak: use `openssl rand -hex 32` (64 hex characters)"
        )


@dataclass(frozen=True)
class Challenge:
    """What the cheap checks learned from a payload whose signature holds."""

    payload: str
    sig_hash: bytes
    expires_at: datetime
    issued: float


# What hostile JSON can raise while being read: a 400-digit integer overflows float(), and so on.
PARSE_ERRORS = (ValueError, KeyError, TypeError, RecursionError, OverflowError, AttributeError)


class Busy(Exception):  # noqa: N818 - a signal for the caller, not a failure
    """Every proof-of-work slot stayed taken for the whole wait."""


def _never_derive(*_: object) -> bytes:
    """Stands in for the key derivation: lets verify_solution stop after the signature check."""
    return b""


class Captcha:
    def __init__(
        self,
        hmac_key: str,
        cost: int,
        ttl_s: int,
        clock: Callable[[], float] = time.time,
        slots: int = 2,
        wait_s: float = 2.0,
        key_prefix: str = "000",
    ) -> None:
        check_hmac_key(hmac_key)
        self._key = hmac_key
        self._cost = cost
        self._prefix = key_prefix
        self._ttl = ttl_s
        self._clock = clock
        self._slots = asyncio.Semaphore(slots)
        self._wait = wait_s

    def challenge(self) -> dict:
        now = int(self._clock())
        made = altcha.create_challenge(
            ALGORITHM,
            cost=self._cost,
            key_prefix=self._prefix,
            hmac_secret=self._key,
            expires_at=now + self._ttl,
            data={"t": now},
        )
        return made.to_dict()

    def precheck(self, payload: str) -> Challenge | None:
        """Cheap gate: well-formed, unexpired, signed by us. Runs no key derivation."""
        if not payload or len(payload) >= 8192:
            return None
        read = self._read(payload)
        if read is None:
            return None
        signature, issued, expires = read
        try:
            checked = altcha.verify_solution(
                payload, hmac_secret=self._key, derive_key=_never_derive
            )
        except PARSE_ERRORS:
            return None
        if checked.expired or checked.invalid_signature is not False:
            return None
        return Challenge(
            payload,
            hashlib.sha256(signature.encode()).digest(),
            datetime.fromtimestamp(expires, UTC),
            issued,
        )

    async def prove(self, challenge: Challenge) -> bool:
        """The expensive check, off the event loop and at most `slots` at a time."""
        try:
            await asyncio.wait_for(self._slots.acquire(), self._wait)
        except TimeoutError:
            raise Busy from None
        try:
            return await run_in_threadpool(self._derive, challenge.payload)
        finally:
            self._slots.release()

    def _derive(self, payload: str) -> bool:
        result = altcha.verify_solution(
            payload,
            hmac_secret=self._key,
            derive_key=altcha.derive_key_pbkdf2,  # gitleaks:allow
        )
        return bool(result.verified)

    def age_s(self, challenge: Challenge) -> float:
        return self._clock() - challenge.issued

    @staticmethod
    def _read(payload: str) -> tuple[str, float, float] | None:
        try:
            blob = json.loads(base64.b64decode(payload, validate=True))
            challenge = blob["challenge"]
            parameters = challenge["parameters"]
            signature = str(challenge["signature"])
            issued = float(parameters["data"]["t"])
            expires = float(parameters["expiresAt"])
        except PARSE_ERRORS:
            return None
        return (signature, issued, expires) if signature else None
