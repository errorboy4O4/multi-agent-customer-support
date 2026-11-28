import socket
import time

import psycopg
import pytest

from support.db import connection
from support.db.connection import database_url, describe_target, require_test_database
from support.llm.config import ConfigError


def test_database_url_missing_names_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    # Never read the developer's real .env in tests.
    monkeypatch.setattr(connection, "load_dotenv", lambda *_args, **_kwargs: False)
    monkeypatch.delenv("TEST_DATABASE_URL", raising=False)
    with pytest.raises(ConfigError, match="TEST_DATABASE_URL"):
        database_url("TEST_DATABASE_URL")


def test_describe_target_hides_password() -> None:
    described = describe_target("postgresql://u:secret@h:5432/d_test")
    assert described == "u@h:5432/d_test"
    assert "secret" not in described


def test_connect_fails_fast_when_server_never_answers() -> None:
    # A socket that completes the TCP handshake and then says nothing. Unlike a closed
    # port (refused at once on Linux), this hangs on every OS without connect_timeout, so
    # the test fails without the fix in CI too.
    with socket.socket() as silent:
        silent.bind(("127.0.0.1", 0))
        silent.listen()
        port = silent.getsockname()[1]
        started = time.monotonic()
        with pytest.raises(psycopg.OperationalError):
            connection.connect(f"postgresql://u:p@127.0.0.1:{port}/x_test")
        assert time.monotonic() - started < 10


def test_guard_refuses_non_test_database() -> None:
    with pytest.raises(ConfigError, match="_test"):
        require_test_database("postgresql://u:p@localhost:5433/support_dev")
    ok = "postgresql://u:p@localhost:5433/support_test"
    assert require_test_database(ok) == ok
