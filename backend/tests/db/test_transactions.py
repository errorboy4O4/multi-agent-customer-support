import psycopg
import pytest

from support.db.connection import connect
from support.db.transactions import require_idle_autocommit

pytestmark = pytest.mark.db


def test_require_idle_autocommit(db: psycopg.Connection, fresh_db: str) -> None:
    require_idle_autocommit(db)
    with db.transaction():
        with pytest.raises(RuntimeError, match="open transaction"):
            require_idle_autocommit(db)
    require_idle_autocommit(db)  # idle again once the block has ended
    # Refused even while idle: its next statement would open a transaction.
    with connect(fresh_db) as no_autocommit:
        with pytest.raises(RuntimeError, match="autocommit"):
            require_idle_autocommit(no_autocommit)
