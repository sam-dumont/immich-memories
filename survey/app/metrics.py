"""Counters for what the service refused, by a fixed reason. Nothing else.

A label is only ever a member of the enums below, so nothing a client wrote (a path, a header, an
origin, a version, an answer) can reach a metric, and the number of series is fixed. No address, no
hash and no time is kept: a counter says how many, never who or when. Counting is a dictionary
increment on the event loop's own thread, so the hot path takes no lock.
"""

from __future__ import annotations

from enum import StrEnum


class Reason(StrEnum):
    BAD_ORIGIN = "bad_origin"  # Sec-Fetch-Site or Origin says another site made the request
    BAD_CONTENT_TYPE = "bad_content_type"  # a submission that is not application/json
    HEADER_TOO_LARGE = "header_too_large"  # request headers past 16 KB (431)
    RATE_LIMITED = "rate_limited"  # a token bucket was empty; the scope says which
    TOO_LARGE = "too_large"  # body past the cap, refused before parsing
    SLOW_BODY = "slow_body"  # the body took too long to arrive (408)
    CUT_OFF = "cut_off"  # the client hung up mid-body
    BAD_JSON = "bad_json"  # the body is not a JSON object
    BAD_CHALLENGE = "bad_challenge"  # no challenge we signed, or an expired one
    REPLAYED = "replayed"  # the challenge was already spent
    INVALID_ANSWER = "invalid_answer"  # the body fails the schema
    HONEYPOT = "honeypot"  # the hidden field was filled: answered ok, nothing stored
    BAD_PROOF = "bad_proof"  # the proof of work does not check out
    BUSY = "busy"  # every proof-check slot stayed busy (503)
    TOO_FAST = "too_fast"  # filled in faster than a person: answered ok, nothing stored
    BLOCK_QUOTA = "block_quota"  # the network block had its share of the day's rows
    DAILY_CAP = "daily_cap"  # the day's rows are all stored
    STORE_FAILED = "store_failed"  # the database failed (503)
    INTERNAL_ERROR = "internal_error"  # an unexpected exception (500)


class Scope(StrEnum):
    CLIENT = "client"  # the client's own bucket
    ATTEMPT_BLOCK = "attempt_block"  # a wider block's generous pre-body bucket
    BLOCK = "block"  # a wider block's bucket: charged per proven submission or challenge


class Metrics:
    def __init__(self) -> None:
        # Every series exists from the start, at zero, so a rate has something to start from.
        self._refusals: dict[tuple[Reason, Scope | None], int] = {
            (reason, scope): 0
            for reason in Reason
            for scope in (list(Scope) if reason is Reason.RATE_LIMITED else [None])
        }
        self._stored = 0
        self._issued = 0

    def refuse(self, reason: Reason, scope: Scope | None = None) -> None:
        """Count one refusal. A reason or scope outside the enums raises ValueError, so a typo
        or a client-controlled string cannot become a label."""
        key = (Reason(reason), None if scope is None else Scope(scope))
        if key not in self._refusals:
            raise ValueError("a rate limit needs a scope, and no other reason has one")
        self._refusals[key] += 1

    def stored(self) -> None:
        self._stored += 1

    def challenge_issued(self) -> None:
        self._issued += 1

    def render(self) -> str:
        """The Prometheus text exposition format, version 0.0.4."""
        lines = [
            "# HELP survey_refusals_total Requests refused or dropped, by reason.",
            "# TYPE survey_refusals_total counter",
        ]
        for (reason, scope), count in self._refusals.items():
            labels = f'reason="{reason.value}"' + (f',scope="{scope.value}"' if scope else "")
            lines.append(f"survey_refusals_total{{{labels}}} {count}")
        lines += [
            "# HELP survey_answers_stored_total Answers stored.",
            "# TYPE survey_answers_stored_total counter",
            f"survey_answers_stored_total {self._stored}",
            "# HELP survey_challenges_issued_total Anti-bot challenges handed out.",
            "# TYPE survey_challenges_issued_total counter",
            f"survey_challenges_issued_total {self._issued}",
        ]
        return "\n".join(lines) + "\n"
