"""The backend's database fixtures, for the suite's database tests (M5 plan, Task 3).

Loaded from backend/tests/conftest.py by its path, so both test trees follow one set of
rules: only a database whose name ends in _test, a skip without TEST_DATABASE_URL
locally, and a fail in CI (REQUIRE_DB=1). It can't be imported by name: the backend's
tests directory isn't a package, and another module called `conftest` would clash.
"""

import importlib.util
from pathlib import Path

_PATH = Path(__file__).resolve().parents[3] / "backend" / "tests" / "conftest.py"
_spec = importlib.util.spec_from_file_location("backend_db_fixtures", _PATH)
assert _spec is not None and _spec.loader is not None
_fixtures = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_fixtures)

db_url = _fixtures.db_url
fresh_db = _fixtures.fresh_db
db = _fixtures.db
