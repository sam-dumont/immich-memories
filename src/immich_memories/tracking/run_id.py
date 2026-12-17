"""Run ID generation utilities."""

from __future__ import annotations

import secrets
import threading
from collections import OrderedDict
from collections.abc import Callable
from datetime import datetime

# Suffixes already handed out, per timestamp second. Only the latest seconds are kept:
# a run id older than that cannot collide with a new one drawn now.
_KEEP_SECONDS = 16
_SUFFIXES = 16**4
_ID_ATTEMPTS = 5
_issued: OrderedDict[str, set[str]] = OrderedDict()
_lock = threading.Lock()


def _draw_suffix() -> str:
    return f"{secrets.randbelow(_SUFFIXES):04x}"


def generate_run_id(timestamp: datetime | None = None) -> str:
    """Generate a run ID that this process never hands out twice.

    Format: YYYYMMDD_HHMMSS_XXXX
    - YYYYMMDD_HHMMSS: Timestamp for human readability and sorting
    - XXXX: 4 lowercase hex characters, redrawn when already issued for that second

    Across processes the store refuses a duplicate run, and the tracker redraws.

    Args:
        timestamp: Optional timestamp to use. Defaults to now.

    Returns:
        A run ID string.

    Examples:
        >>> run_id = generate_run_id()
        >>> print(run_id)  # e.g., "20260105_143052_a7b3"
    """
    if timestamp is None:
        timestamp = datetime.now()
    ts_str = timestamp.strftime("%Y%m%d_%H%M%S")

    with _lock:
        used = _issued.setdefault(ts_str, set())
        _issued.move_to_end(ts_str)
        while len(_issued) > _KEEP_SECONDS:
            _issued.popitem(last=False)
        if len(used) >= _SUFFIXES:
            raise RuntimeError(f"Every run id for {ts_str} is already in use")
        suffix = _draw_suffix()
        while suffix in used:
            suffix = _draw_suffix()
        used.add(suffix)
    return f"{ts_str}_{suffix}"


def save_with_redraw(
    save: Callable[[str], None],
    run_id: str,
    *,
    generated: bool,
    draw: Callable[[], str] = generate_run_id,
) -> str:
    """Save a new run under `run_id`; on a clash with another process, redraw a generated id.

    `save` raises `DuplicateRunError` when the id is taken. A caller-given id is never
    replaced: the clash is its to handle. Returns the id the run was saved under.
    """
    from immich_memories.tracking.run_lifecycle_errors import DuplicateRunError

    for attempt in range(_ID_ATTEMPTS):
        try:
            save(run_id)
            return run_id
        except DuplicateRunError:
            if not generated or attempt == _ID_ATTEMPTS - 1:
                raise
            run_id = draw()
    raise AssertionError("unreachable")  # pragma: no cover


def parse_run_id(run_id: str) -> datetime | None:
    """Parse a run ID to extract its timestamp.

    Args:
        run_id: A run ID in the format YYYYMMDD_HHMMSS_XXXX

    Returns:
        The datetime from the run ID, or None if parsing fails.

    Examples:
        >>> ts = parse_run_id("20260105_143052_a7b3")
        >>> print(ts)  # 2026-01-05 14:30:52
    """
    try:
        # Extract timestamp portion (first 15 characters: YYYYMMDD_HHMMSS)
        ts_str = run_id[:15]
        return datetime.strptime(ts_str, "%Y%m%d_%H%M%S")
    except (ValueError, IndexError):
        return None


def is_valid_run_id(run_id: str) -> bool:
    """Check if a string is a valid run ID format.

    Args:
        run_id: String to check.

    Returns:
        True if the string matches the run ID format.

    Examples:
        >>> is_valid_run_id("20260105_143052_a7b3")
        True
        >>> is_valid_run_id("invalid")
        False
    """
    if len(run_id) != 20:  # YYYYMMDD_HHMMSS_XXXX = 8+1+6+1+4 = 20
        return False

    # Check format: YYYYMMDD_HHMMSS_XXXX
    parts = run_id.split("_")
    if len(parts) != 3:
        return False

    date_part, time_part, hash_part = parts

    # Validate lengths
    if len(date_part) != 8 or len(time_part) != 6 or len(hash_part) != 4:
        return False

    # Validate that timestamp is parseable
    return parse_run_id(run_id) is not None
