"""The backend's database fixtures, for the suite's database tests (M5 plan, Task 3).

Loaded from backend/tests/conftest.py by its path, so both test trees follow one set of
rules: only a database whose name ends in _test, a skip without TEST_DATABASE_URL
locally, and a fail in CI (REQUIRE_DB=1). It can't be imported by name: the backend's
tests directory isn't a package, and another module called `conftest` would clash.
"""

import importlib.util
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

_BACKEND_TESTS = Path(__file__).resolve().parents[3] / "backend" / "tests"


def _load(name: str, file: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, _BACKEND_TESTS / file)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_fixtures = _load("backend_db_fixtures", "conftest.py")
_fakes = _load("backend_fakes", "fakes.py")

db_url = _fixtures.db_url
fresh_db = _fixtures.fresh_db
db = _fixtures.db


@pytest.fixture
def scripted() -> Any:
    """The backend's ScriptedChatModel class (M4): replies and errors in order, no network."""
    return _fakes.ScriptedChatModel
