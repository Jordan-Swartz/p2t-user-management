"""
tests/unit/test_db.py
---------------------

Engine configuration safety and bounds, checked without connecting:
parameters hidden from errors, stale connections replaced, timeouts set.
"""

from typing import Any

import pytest

from backend import db
from backend.settings import Settings


def test_engine_hides_bound_parameters_and_pings_connections() -> None:
    """Guards that SQL errors never carry submitted values and dropped connections are replaced."""
    engine = db.create_db_engine(Settings(_env_file=None))

    assert engine.hide_parameters is True
    assert engine.pool._pre_ping is True
    assert engine.pool.timeout() == db.POOL_TIMEOUT_SECONDS


def test_engine_bounds_connect_and_statement_time(monkeypatch: pytest.MonkeyPatch) -> None:
    """Guards that an unreachable or slow database cannot hang a request indefinitely."""
    captured: dict[str, Any] = {}

    def fake_create_engine(url: str, **kwargs: Any) -> None:
        """helper: record the arguments create_db_engine passes to SQLAlchemy."""
        captured.update(kwargs)

    monkeypatch.setattr(db, "create_engine", fake_create_engine)
    db.create_db_engine(Settings(_env_file=None))

    connect_args = captured["connect_args"]
    assert connect_args["connect_timeout"] == db.CONNECT_TIMEOUT_SECONDS
    assert connect_args["options"] == f"-c statement_timeout={db.STATEMENT_TIMEOUT_MS}"
