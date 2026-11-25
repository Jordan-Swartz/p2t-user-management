"""
tests/unit/test_logging_config.py
---------------------------------

Sanitized exception summaries and the JSON line format.
"""

import json
import logging

from backend.logging_config import JsonFormatter, describe_exception, request_id_var

LEAK_MARKER = "Quokka-Leak-Marker"


def _raise_wrapped() -> None:
    """helper: raise a RuntimeError chained from a ValueError, both holding a value."""
    try:
        raise ValueError(f"bad {LEAK_MARKER}")
    except ValueError as inner:
        raise RuntimeError(f"wrapped {LEAK_MARKER}") from inner


def test_describe_exception_keeps_types_and_locations_but_not_messages() -> None:
    """Guards that diagnostics stay useful (types, chain, frames) without the message text."""
    try:
        _raise_wrapped()
    except RuntimeError as exc:
        summary = describe_exception(exc)

    assert summary["exception_type"] == "builtins.RuntimeError"
    assert summary["exception_causes"] == ["builtins.ValueError"]
    assert any(
        frame.startswith("tests/unit/test_logging_config.py:") for frame in summary["frames"]
    )
    assert LEAK_MARKER not in json.dumps(summary)


def test_json_formatter_adds_request_id_fields_and_safe_exception() -> None:
    """Guards the log line shape and that exc_info from any logger is sanitized."""
    try:
        _raise_wrapped()
    except RuntimeError as exc:
        record = logging.LogRecord(
            "any.library", logging.ERROR, __file__, 1, "failed", None, (type(exc), exc, None)
        )
    record.fields = {"user_id": 3}
    token = request_id_var.set("abc123")
    try:
        line = json.loads(JsonFormatter().format(record))
    finally:
        request_id_var.reset(token)

    assert line["message"] == "failed"
    assert line["request_id"] == "abc123"
    assert line["user_id"] == 3
    assert line["exception_type"] == "builtins.RuntimeError"
    assert LEAK_MARKER not in json.dumps(line)
