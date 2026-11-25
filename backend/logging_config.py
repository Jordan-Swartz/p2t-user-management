"""
backend/logging_config.py
-------------------------

Structured (JSON lines) logging to stdout, with the current request ID.

configure_logging() is called once by create_app() (backend/main.py). Every
module then logs with the standard library (`logging.getLogger(__name__)`);
structured fields go in `extra={"fields": {...}}`.

Each line looks like:
  {"timestamp": "...", "level": "INFO", "logger": "backend.middleware",
   "message": "request completed", "request_id": "3f2a...", "method": "GET", ...}

Safety:
  - Exceptions attached to any record (logger.exception, or a library logging
    with exc_info) are reduced to their type names and code locations by
    describe_exception(); exception messages are dropped because database and
    validation errors can quote submitted values or SQL parameters.
  - Uvicorn's loggers are routed through the same handler, so there is one
    format; its access log stays disabled (see docker/entrypoint.sh).
"""

import json
import logging
import sys
import traceback
from contextvars import ContextVar
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

# Set by RequestContextMiddleware for the duration of each HTTP request.
# Starlette copies the context into the threadpool that runs sync endpoints,
# so service-layer log lines carry the same ID.
request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)

# Frames kept per exception: every frame in this project's code (backend/,
# which shows the route -> service path) plus the innermost library frames
# (which show where the failure surfaced, e.g. inside psycopg), so one line
# stays readable without dropping the frames that matter.
MAX_LIBRARY_FRAMES = 8
APP_PACKAGE_PREFIX = "backend/"
# repository root (the parent of backend/), used to shorten frame paths
PROJECT_ROOT = Path(__file__).resolve().parents[1]

# Libraries whose INFO output would be noise or could echo SQL.
_QUIET_LOGGERS = {"sqlalchemy": logging.WARNING, "alembic": logging.INFO}


def describe_exception(exc: BaseException) -> dict[str, Any]:
    """Summarize an exception as type names and file:line locations, without its message."""
    all_frames = [
        f"{_short_path(frame.filename)}:{frame.lineno} in {frame.name}"
        for frame in traceback.extract_tb(exc.__traceback__)
    ]
    library_indexes = [
        index for index, frame in enumerate(all_frames) if not frame.startswith(APP_PACKAGE_PREFIX)
    ]
    kept_library = set(library_indexes[-MAX_LIBRARY_FRAMES:])
    frames = [
        frame
        for index, frame in enumerate(all_frames)
        if frame.startswith(APP_PACKAGE_PREFIX) or index in kept_library
    ]
    # the chain shows e.g. psycopg.OperationalError under sqlalchemy's wrapper
    causes = []
    current = exc.__cause__ or exc.__context__
    while current is not None and len(causes) < 5:
        causes.append(_type_name(current))
        current = current.__cause__ or current.__context__
    return {
        "exception_type": _type_name(exc),
        "exception_causes": causes,
        "frames": frames,
    }


def _type_name(exc: BaseException) -> str:
    """helper: fully qualified exception class name, e.g. sqlalchemy.exc.OperationalError."""
    cls = type(exc)
    return f"{cls.__module__}.{cls.__qualname__}"


def _short_path(filename: str) -> str:
    """helper: show project files relative to the repo root and libraries from site-packages."""
    # checked first: the virtualenv may live inside the project (/app/.venv)
    if "site-packages/" in filename:
        return filename.split("site-packages/", 1)[1]
    path = Path(filename)
    if path.is_relative_to(PROJECT_ROOT):
        return path.relative_to(PROJECT_ROOT).as_posix()
    return filename


class JsonFormatter(logging.Formatter):
    """Render each record as one JSON object per line."""

    def format(self, record: logging.LogRecord) -> str:
        """Build the JSON line: standard fields, request ID, extras, safe exception summary."""
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": request_id_var.get(),
        }
        payload.update(getattr(record, "fields", {}))
        if record.exc_info and record.exc_info[1] is not None:
            payload.update(describe_exception(record.exc_info[1]))
        return json.dumps(payload, default=str)


class _JsonStdoutHandler(logging.StreamHandler):
    """Marker subclass so configure_logging() can find and replace its own handler."""


def configure_logging(level: int = logging.INFO) -> None:
    """Install the JSON stdout handler on the root logger (safe to call repeatedly)."""
    root = logging.getLogger()
    # replace only our own handler, so tools such as pytest's caplog keep theirs
    for handler in list(root.handlers):
        if isinstance(handler, _JsonStdoutHandler):
            root.removeHandler(handler)
    handler = _JsonStdoutHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root.addHandler(handler)
    root.setLevel(level)

    # uvicorn installs its own plain-text handlers before importing the app;
    # send its records through the root JSON handler instead
    for name in ("uvicorn", "uvicorn.error"):
        uvicorn_logger = logging.getLogger(name)
        uvicorn_logger.handlers.clear()
        uvicorn_logger.propagate = True
    # raw access lines include query strings and client addresses
    logging.getLogger("uvicorn.access").disabled = True

    for name, quiet_level in _QUIET_LOGGERS.items():
        logging.getLogger(name).setLevel(quiet_level)
