"""The automation's start waits for an Immich that restarts, as the film it starts does.

Before a film begins, the night asks Immich whether its key works and what the library holds.
Both share one `api/outage.py` watch, with a run's own limit. An address no check ever reached
is as likely a typo as a restart, so only one that has answered before is waited for: the store
keeps a fingerprint of it, because a restarted node starts this process afresh too.
"""

from __future__ import annotations

import logging

import sqlalchemy as sa

from immich_memories.api.outage import OutageWatch
from immich_memories.automation.models import AutomationAttempt
from immich_memories.automation.state_store import AutomationStateStore
from immich_memories.config.loader import Config
from immich_memories.db import now_db, open_store, upsert
from immich_memories.db.tables.store_meta import store_meta
from immich_memories.operations.phases import OperationalPhase, PhaseEvent
from immich_memories.progress_text import Stage, coded
from immich_memories.security import credential_fingerprint

logger = logging.getLogger(__name__)

# The `store_meta` key of the Immich address that last answered automation.
ANSWERED_KEY = "immich_answered"


def _address(config: Config) -> str:
    # A URL can carry a login, so the store holds its fingerprint.
    return credential_fingerprint(config.immich.url.rstrip("/"))


def _has_answered(config: Config) -> bool:
    with open_store(config).connect() as connection:
        known = connection.execute(
            sa.select(store_meta.c.value).where(store_meta.c.key == ANSWERED_KEY)
        ).scalar()
    return known == _address(config)


def remember_immich_answered(config: Config) -> None:
    """Keep that this address is a working Immich; written once per address."""
    try:
        if _has_answered(config):
            return
        with open_store(config).begin() as connection:
            upsert(
                connection,
                store_meta,
                [{"key": ANSWERED_KEY, "value": _address(config), "updated_at": now_db()}],
                ["key"],
            )
    except Exception:  # WHY: a note for a later night cannot fail this one
        logger.warning("Could not remember that Immich answered", exc_info=True)


def watch_for_start(
    config: Config, state: AutomationStateStore, attempt: AutomationAttempt
) -> OutageWatch | None:
    """The watch this decision's checks share, or None for an address that never answered."""
    if not config.immich.url or not _has_answered(config):
        return None
    last = ""

    def announce(waited: int, limit: int) -> None:
        nonlocal last
        message = coded(Stage.IMMICH_WAITING, waited=waited, limit=limit)
        if message == last:
            return
        last = message
        try:
            # Phases only move forward, so the wait is told under the one the attempt is in.
            now = state.get_attempt(attempt.id)
            phase = (now and now.last_phase) or OperationalPhase.DISCOVERY
            state.update_phase(attempt.id, PhaseEvent(phase, 0, 0, message, waited * 60.0))
        except Exception:  # WHY: status persistence cannot abort the daily decision
            logger.warning("Could not persist that automation waits for Immich")

    watch = OutageWatch(stops_the_run=True, announce=announce)
    watch.heard_from(config.immich.url.rstrip("/"))
    return watch
