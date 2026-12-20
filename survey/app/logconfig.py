"""Logging that cannot leak: one line per record, an exception shows its type and nothing else.

A traceback carries source lines, local values and sometimes request data, so none is ever
written, not even one that a library has already folded into a message. The database driver's
messages carry the host, port and user, so only the exception type is written for them.
uvicorn's own loggers use this too (see app/serve.py), minus the per-request warnings an outsider
could produce at will.
"""

from __future__ import annotations

import logging

TRACEBACK = "Traceback (most recent call last)"
# What uvicorn says about the process itself. Everything else it logs below ERROR is about a
# request or a connection, which a stranger can produce by the thousand.
LIFECYCLE = (
    "Started server process", "Waiting for application", "Application startup complete",
    "Application shutdown complete", "Uvicorn running on", "Shutting down",
    "Finished server process", "Waiting for connections to close", "Waiting for background tasks",
)  # fmt: skip


def exception_type(text: str) -> str:
    """The exception class named on the last line of a formatted traceback."""
    last = [line for line in text.splitlines() if line.strip()][-1]
    return last.split(":", 1)[0].strip()


class QuietFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        kind = record.exc_info[0] if record.exc_info else None
        if record.name.startswith("psycopg"):
            # The driver's text names the host, port and user: keep the exception type only.
            args = record.args if isinstance(record.args, tuple) else ()
            types = [type(a).__name__ for a in args if isinstance(a, BaseException)]
            record.msg, record.args = f"database {', '.join(types) or 'event'}", None
        elif TRACEBACK in (text := record.getMessage()):
            record.msg, record.args = exception_type(text), None  # a traceback as one message
        record.exc_info = record.exc_text = record.stack_info = None
        line = super().format(record)
        if kind is not None:
            line = f"{line} [{kind.__name__}]"
        return " ".join(line.split())  # one line: no log forging through a newline in a message


class LifecycleOnly(logging.Filter):
    """uvicorn's records: its start and stop lines and anything ERROR or worse, nothing else."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.levelno >= logging.ERROR:
            return True
        return record.levelno == logging.INFO and record.getMessage().startswith(LIFECYCLE)


def log_config() -> dict:
    """uvicorn's log_config: its two loggers and ours, one stderr handler, QuietFormatter."""
    handler = {
        "class": "logging.StreamHandler",
        "formatter": "default",
        "stream": "ext://sys.stderr",
    }
    uvicorn_handler = {**handler, "filters": ["lifecycle"]}
    return {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {
            "default": {
                "()": "app.logconfig.QuietFormatter",
                "fmt": "%(levelname)s %(name)s: %(message)s",
            }
        },
        "filters": {"lifecycle": {"()": "app.logconfig.LifecycleOnly"}},
        "handlers": {"default": handler, "uvicorn": uvicorn_handler},
        "loggers": {
            "uvicorn": {"handlers": ["uvicorn"], "level": "INFO", "propagate": False},
            "uvicorn.error": {"level": "INFO"},
            "uvicorn.access": {"handlers": [], "level": "CRITICAL", "propagate": False},
            "survey": {"handlers": ["default"], "level": "INFO", "propagate": False},
            "psycopg": {"handlers": ["default"], "level": "WARNING", "propagate": False},
        },
    }
