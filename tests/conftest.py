"""
tests/conftest.py
-----------------

Shared test setup, loaded by pytest before any test module is imported.

Nothing here touches configuration: backend.main builds no app at import time,
so importing it never reads the environment or a .env file. Each suite owns
its configuration instead:
  - tests/unit/conftest.py      clears every settings variable and .env for
                                each unit test and supplies a placeholder URL
  - tests/integration/conftest.py  reads DATABASE_URL from the test container
                                and refuses any database not named *_test
"""
