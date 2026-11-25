"""
tests/conftest.py
-----------------

Shared test setup, loaded by pytest before any test module is imported.

backend.main builds a module-level app on import, and Settings requires
DATABASE_URL. Unit tests never connect to a database, so a syntactically valid
placeholder is enough; integration tests get a real URL from their container
environment, which this setdefault leaves untouched.
"""

import os

# placeholder only: port 9 (discard) on loopback, nothing listens there
os.environ.setdefault(
    "DATABASE_URL", "postgresql+psycopg://unit:unit@127.0.0.1:9/unit_tests_never_connect"
)
