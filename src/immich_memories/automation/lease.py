"""The lease one automation decision holds, so two of them never run at once."""

from __future__ import annotations

from pathlib import Path

from immich_memories.automation.models import ALREADY_RUNNING
from immich_memories.config.loader import Config
from immich_memories.db import Store, open_store
from immich_memories.db.leases import Lease, LeaseHeldError


class AutomationAlreadyRunningError(RuntimeError):
    """Another process owns the configured automation lease."""


class AutomationLease:
    """Nonblocking lease for one config-scoped automation decision.

    A lock file on a SQLite store; on PostgreSQL an advisory lock, so every host sharing the
    store agrees on who is running.
    """

    def __init__(self, lock_path: Path, store: Store | None = None) -> None:
        self._lease = Lease("automation", lock_path, store)

    def acquire(self) -> None:
        """Take the lease, or refuse because another process already holds it."""
        try:
            self._lease.acquire()
        except LeaseHeldError:
            raise AutomationAlreadyRunningError(ALREADY_RUNNING) from None

    def release(self) -> None:
        """Drop the lease. Safe to call when it was never taken."""
        self._lease.release()

    def held_elsewhere(self) -> bool:
        """Whether a live process holds the lease, read without keeping it."""
        return self._lease.held_elsewhere()

    def __enter__(self) -> AutomationLease:
        self.acquire()
        return self

    def __exit__(self, *exc: object) -> None:
        self.release()


def automation_lease(config: Config) -> AutomationLease:
    """The lease every automation decision of this config takes, whichever process runs it."""
    return AutomationLease(config.cache.database_path.parent / ".auto.lock", open_store(config))
