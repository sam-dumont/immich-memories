"""Preflight surfacing of the store/legacy-import warnings an upgrading `--config` user needs."""

from __future__ import annotations

from immich_memories.config import Config
from immich_memories.db.bootstrap import resolve_location
from immich_memories.db.inventory import missing_tables_notice
from immich_memories.db.status import store_status
from immich_memories.preflight import CheckResult, CheckStatus
from immich_memories.store_migration_notice import store_migration_warnings


def check_store_location(config: Config) -> CheckResult:
    """Flag a store or legacy import an upgrading `--config` user could otherwise miss."""
    warnings = store_migration_warnings(config)
    if not warnings:
        return CheckResult(
            name="Store location", status=CheckStatus.OK, message="Store location unchanged"
        )
    return CheckResult(
        name="Store location",
        status=CheckStatus.WARNING,
        message="This config's store or legacy import needs attention",
        details=" ".join(warnings),
    )


def check_store_tables(config: Config) -> CheckResult:
    """Say so when the store lacks tables it should have by its own word; nothing is repaired."""
    try:
        missing = store_status(resolve_location(config)).missing
    except Exception as error:  # WHY: no store to read is a row of this report, never its end
        return CheckResult(
            name="Store tables",
            status=CheckStatus.WARNING,
            message=f"The store could not be read ({type(error).__name__})",
            details="Run `immich-memories store status` to see why.",
        )
    if not missing:
        return CheckResult(
            name="Store tables", status=CheckStatus.OK, message="No table is missing"
        )
    return CheckResult(
        name="Store tables",
        status=CheckStatus.ERROR,
        message=f"The store lacks {len(missing)} of its tables",
        details=missing_tables_notice(missing),
    )
