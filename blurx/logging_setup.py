"""Logging setup with per-job correlation ids."""

from __future__ import annotations

import logging
import logging.handlers
import sys
from contextvars import ContextVar
from pathlib import Path

job_id_var: ContextVar[str] = ContextVar("blurx_job_id", default="-")

_CONFIGURED = False
_HANDLER_MARKER = "_blurx_handler"


class JobContextFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.job_id = job_id_var.get()
        return True


_FORMAT = "%(asctime)s %(levelname)-7s [%(job_id)s] %(name)s: %(message)s"


def configure_logging(
    level: str = "INFO",
    *,
    log_file: str | Path | None = None,
    force: bool = False,
) -> logging.Logger:
    """Configure the ``blurx`` logger once. Safe to call repeatedly."""
    global _CONFIGURED
    logger = logging.getLogger("blurx")
    resolved_level = getattr(logging, level.upper(), logging.INFO)
    logger.setLevel(resolved_level)
    logger.propagate = False

    if _CONFIGURED and not force:
        for handler in logger.handlers:
            handler.setLevel(resolved_level)
        return logger

    for handler in list(logger.handlers):
        if getattr(handler, _HANDLER_MARKER, False):
            logger.removeHandler(handler)
            handler.close()

    formatter = logging.Formatter(_FORMAT)
    context_filter = JobContextFilter()

    stream = logging.StreamHandler(sys.stderr)
    stream.setFormatter(formatter)
    stream.setLevel(resolved_level)
    stream.addFilter(context_filter)
    setattr(stream, _HANDLER_MARKER, True)
    logger.addHandler(stream)

    if log_file:
        path = Path(log_file).expanduser()
        path.parent.mkdir(parents=True, exist_ok=True)
        rotating = logging.handlers.RotatingFileHandler(
            path, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8"
        )
        rotating.setFormatter(formatter)
        rotating.setLevel(resolved_level)
        rotating.addFilter(context_filter)
        setattr(rotating, _HANDLER_MARKER, True)
        logger.addHandler(rotating)

    _CONFIGURED = True
    return logger


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(f"blurx.{name}" if name != "blurx" else name)
