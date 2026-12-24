"""IP hashing and the quota caps (M6 plan, decisions 7 and 8; D13)."""

import logging
import threading
import uuid
from collections.abc import Callable
from typing import Any

import psycopg
import pytest
from api_helpers import chat_client, settings_for, start
from concurrency import (
    STRICTER_DEFAULTS,
    run_in_thread,
    set_default_isolation,
    wait_until_blocked,
)
from fakes import ScriptedChatModel
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from support.api.address import UNIDENTIFIED
from support.api.app import create_app
from support.api.quota import CAP_LOCK, SESSION_CAPS, CapReached, hash_ip
from support.api.sessions import start_session
from support.api.settings import Caps
from support.auth.tokens import token_hash
from support.db.conversations import create_conversation
from support.db.messages import MessageRow, append_message
from support.seed.build import STORE_NOW


def test_hash_ip_is_keyed() -> None:
    first = hash_ip("203.0.113.7", "key-one")
    assert first == hash_ip("203.0.113.7", "key-one")
    assert first != hash_ip("203.0.113.7", "key-two")
    assert first != hash_ip("203.0.113.8", "key-one")
    assert "203.0.113.7" not in first and len(first) == 64  # hex SHA-256


# The caps (D13; M6 plan, decision 7; Review Focus 5). The log tables are never cleared
# between tests, so each test gets its own IP hash key, or measures the total first.

LIMIT = "Demo limit reached, try again tomorrow."
WIDE = 10_000


def _api(
    fresh_db: str, model: ScriptedChatModel, caps: Caps, ip_key: str | None = None
) -> TestClient:
    settings = settings_for(fresh_db, caps, ip_key=ip_key or f"cap-test-{uuid.uuid4().hex}")
    return TestClient(create_app(settings, chat_client(model)))


def _send(api: TestClient, headers: dict[str, str], model: ScriptedChatModel) -> int:
    model.replies.extend([AIMessage("orders"), AIMessage("Hi.")])
    response = api.post("/api/chat", headers=headers, json={"text": "Hello"})
    if response.status_code == 429:
        assert response.json() == {"detail": LIMIT}
        model.replies.clear()  # the model was never called
    return response.status_code


def _live_total(db: psycopg.Connection) -> int:
    """Customer messages in the last 24 hours outside the evals: what the total cap counts."""
    row = db.execute(
        "SELECT count(*) FROM log.messages m JOIN log.conversations c"
        " ON c.id = m.conversation_id WHERE m.role = 'user'"
        " AND m.created_at > now() - interval '24 hours'"
        " AND c.run_id IS NULL AND c.test_id IS NULL"
    ).fetchone()
    assert row is not None
    return int(row[0])


@pytest.mark.db
def test_message_over_the_session_cap_is_429_before_any_model_call(
    db: psycopg.Connection, fresh_db: str
) -> None:
    model = ScriptedChatModel(replies=[])
    with _api(fresh_db, model, Caps(per_session=2, per_ip=WIDE, total=WIDE)) as api:
        headers = start(api)
        assert [_send(api, headers, model) for _ in range(3)] == [200, 200, 429]
    assert len(model.calls) == 4  # two turns, router and specialist each
    row = db.execute(
        "SELECT count(*) FROM log.messages m JOIN store.sessions s"
        " ON s.conversation_id = m.conversation_id WHERE s.token_hash = %s AND m.role = 'user'",
        (token_hash(headers["X-Session-Token"]),),
    ).fetchone()
    assert row == (2,)  # the refused message wasn't saved


@pytest.mark.db
def test_ip_cap_counts_across_sessions(db: psycopg.Connection, fresh_db: str) -> None:
    model = ScriptedChatModel(replies=[])
    with _api(fresh_db, model, Caps(per_session=WIDE, per_ip=2, total=WIDE)) as api:
        first, second = start(api, 1), start(api, 2)
        assert _send(api, first, model) == 200
        assert _send(api, second, model) == 200
        assert _send(api, second, model) == 429
        assert _send(api, start(api, 3), model) == 429  # a new session doesn't reset it


@pytest.mark.db
def test_total_cap_ignores_eval_conversations(db: psycopg.Connection, fresh_db: str) -> None:
    model = ScriptedChatModel(replies=[])
    caps = Caps(per_session=WIDE, per_ip=WIDE, total=_live_total(db) + 1)
    for marker in ({"run_id": "cap-test-run"}, {"test_id": "cap-test"}):
        evals = create_conversation(db, 1, architecture="router", **marker)
        for _ in range(5):
            append_message(db, evals, MessageRow(role="user", content="eval message"))
    with _api(fresh_db, model, caps) as api:
        headers = start(api)
        assert _send(api, headers, model) == 200
        assert _send(api, start(api, 2), model) == 429  # the total counts every visitor


@pytest.mark.db
def test_refused_messages_dont_count(
    db: psycopg.Connection, db2: psycopg.Connection, fresh_db: str
) -> None:
    model = ScriptedChatModel(replies=[])
    with _api(fresh_db, model, Caps(per_session=1, per_ip=WIDE, total=WIDE)) as api:
        headers = start(api)
        assert api.post("/api/chat", headers=headers, json={"text": " "}).status_code == 422
        row = db.execute(
            "SELECT conversation_id FROM store.sessions WHERE token_hash = %s",
            (token_hash(headers["X-Session-Token"]),),
        ).fetchone()
        assert row is not None
        db2.execute("SELECT pg_advisory_lock(6, %s::int)", (row[0],))
        try:
            assert api.post("/api/chat", headers=headers, json={"text": "Hi"}).status_code == 409
        finally:
            db2.execute("SELECT pg_advisory_unlock(6, %s::int)", (row[0],))
        assert _send(api, headers, model) == 200  # neither refusal used the one message
        assert _send(api, headers, model) == 429


@pytest.mark.db
def test_messages_older_than_a_day_dont_count(db: psycopg.Connection, fresh_db: str) -> None:
    key = f"cap-test-{uuid.uuid4().hex}"
    old = create_conversation(db, 1, architecture="router", ip_hash=hash_ip("testclient", key))
    for _ in range(3):
        append_message(db, old, MessageRow(role="user", content="yesterday"))
    db.execute(
        "UPDATE log.messages SET created_at = now() - interval '25 hours'"
        " WHERE conversation_id = %s",
        (old,),
    )
    model = ScriptedChatModel(replies=[])
    with _api(fresh_db, model, Caps(per_session=WIDE, per_ip=1, total=WIDE), key) as api:
        headers = start(api)
        assert _send(api, headers, model) == 200  # the three from yesterday are outside
        assert _send(api, headers, model) == 429


# The session caps (M7 plan, decision 5): each new session writes a log.conversations row
# that survives reseeds, and Neon's free plan has 1 GB.


def _live_sessions(db: psycopg.Connection) -> int:
    """Demo conversations started in the last 24 hours: what the session total counts."""
    row = db.execute(
        "SELECT count(*) FROM log.conversations WHERE created_at > now() - interval '24 hours'"
        " AND run_id IS NULL AND test_id IS NULL"
    ).fetchone()
    assert row is not None
    return int(row[0])


def _conversations(db: psycopg.Connection) -> int:
    row = db.execute("SELECT count(*) FROM log.conversations").fetchone()
    assert row is not None
    return int(row[0])


def _new_session(api: TestClient, headers: dict[str, str] | None = None) -> int:
    response = api.post("/api/sessions", json={"customer_id": 1}, headers=headers or {})
    if response.status_code == 429:
        assert response.json() == {"detail": LIMIT}
    return response.status_code


@pytest.mark.db
def test_session_cap_per_ip(db: psycopg.Connection, fresh_db: str) -> None:
    model = ScriptedChatModel(replies=[])
    caps = Caps(per_session=WIDE, per_ip=WIDE, total=WIDE, sessions_per_ip=2, sessions_total=WIDE)
    with _api(fresh_db, model, caps) as api:
        assert [_new_session(api), _new_session(api)] == [200, 200]
        before = _conversations(db)
        assert _new_session(api) == 429
        assert _conversations(db) == before  # a refused session writes nothing


@pytest.mark.db
def test_session_cap_total(db: psycopg.Connection, fresh_db: str) -> None:
    model = ScriptedChatModel(replies=[])
    caps = Caps(sessions_per_ip=WIDE, sessions_total=_live_sessions(db) + 1)
    with _api(fresh_db, model, caps) as api:
        assert _new_session(api) == 200
        assert _new_session(api) == 429


@pytest.mark.db
def test_eval_conversations_never_count_toward_the_session_cap(
    db: psycopg.Connection, fresh_db: str
) -> None:
    model = ScriptedChatModel(replies=[])
    caps = Caps(sessions_per_ip=WIDE, sessions_total=_live_sessions(db) + 1)
    for marker in ({"run_id": "session-cap-run"}, {"test_id": "session-cap-test"}):
        create_conversation(db, 1, architecture="router", **marker)
    with _api(fresh_db, model, caps) as api:
        assert _new_session(api) == 200


def _ip_hash(db: psycopg.Connection, token: str) -> str:
    row = db.execute(
        "SELECT c.ip_hash FROM store.sessions s JOIN log.conversations c"
        " ON c.id = s.conversation_id WHERE s.token_hash = %s",
        (token_hash(token),),
    ).fetchone()
    assert row is not None
    return str(row[0])


@pytest.mark.db
def test_new_session_hashes_the_forwarded_address_when_hops_is_1(
    db: psycopg.Connection, fresh_db: str
) -> None:
    settings = settings_for(fresh_db, proxy_hops=1)
    model = ScriptedChatModel(replies=[])
    with TestClient(create_app(settings, chat_client(model))) as api:

        def token(forwarded: str) -> str:
            response = api.post(
                "/api/sessions", json={"customer_id": 1}, headers={"X-Forwarded-For": forwarded}
            )
            assert response.status_code == 200, response.text
            return response.json()["token"]

        forged_a = _ip_hash(db, token("6.6.6.6, 203.0.113.9"))
        forged_b = _ip_hash(db, token("7.7.7.7, 203.0.113.9"))
        other = _ip_hash(db, token("6.6.6.6, 203.0.113.10"))
    assert forged_a == forged_b == hash_ip("203.0.113.9", settings.ip_hash_key)
    assert other != forged_a


# D24: on Render the caps count CF-Connecting-IP, and fail closed without it.

CF_VISITOR = "203.0.113.7"


def _cf_session(api: TestClient, headers: dict[str, str]) -> str:
    response = api.post("/api/sessions", json={"customer_id": 1}, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["token"]


@pytest.mark.db
def test_with_cf_trusted_the_session_hashes_cf_connecting_ip(
    db: psycopg.Connection, fresh_db: str
) -> None:
    settings = settings_for(fresh_db, proxy_hops=1, trust_cf=True, ip_key=f"cf-{uuid.uuid4()}")
    with TestClient(create_app(settings, chat_client(ScriptedChatModel(replies=[])))) as api:
        a = _ip_hash(
            db,
            _cf_session(
                api,
                {
                    "CF-Connecting-IP": CF_VISITOR,
                    "X-Forwarded-For": f"6.6.6.6, {CF_VISITOR}, 10.0.0.2",
                },
            ),
        )
        b = _ip_hash(
            db,
            _cf_session(
                api,
                {
                    "CF-Connecting-IP": CF_VISITOR,
                    "X-Forwarded-For": f"7.7.7.7, {CF_VISITOR}, 10.0.0.3",
                },
            ),
        )
    assert a == b == hash_ip(CF_VISITOR, settings.ip_hash_key)


@pytest.mark.db
def test_with_cf_trusted_a_missing_header_is_the_shared_unidentified_count(
    db: psycopg.Connection, fresh_db: str, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING, logger="support")
    settings = settings_for(fresh_db, proxy_hops=1, trust_cf=True, ip_key=f"cf-{uuid.uuid4()}")
    with TestClient(create_app(settings, chat_client(ScriptedChatModel(replies=[])))) as api:
        stored = _ip_hash(db, _cf_session(api, {"X-Forwarded-For": "192.0.2.1"}))
    assert stored == hash_ip(UNIDENTIFIED, settings.ip_hash_key)
    warnings = [
        r
        for r in caplog.records
        if r.levelno == logging.WARNING and "visitor address" in r.getMessage()
    ]
    assert len(warnings) == 1
    assert "192.0.2.1" not in caplog.text and "testclient" not in caplog.text


# D25: simultaneous requests can't pass a cap. A barrier after the check holds the first
# request there until the second has checked too: without the lock both pass the check
# before either inserts; with it, the second waits on the lock and never reaches the
# barrier, which then times out and lets the first go on.

RACE_BARRIER_S = 1.0


def _hold_after_check(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    from support.api import customer, quota, sessions

    original = getattr(quota, name)
    barrier = threading.Barrier(2, timeout=RACE_BARRIER_S)

    def held(*args: Any, **kwargs: Any) -> Any:
        result = original(*args, **kwargs)
        try:
            barrier.wait()
        except threading.BrokenBarrierError:
            pass
        return result

    for module in (customer, sessions):  # wherever the route's code imports it from
        monkeypatch.setattr(module, name, held, raising=False)


def _two_at_once(api: TestClient, send: Callable[[], int]) -> list[int]:
    futures = [run_in_thread(send) for _ in range(2)]
    return sorted(f.result(timeout=30) for f in futures)


def _sessions_for(db: psycopg.Connection, key: str) -> int:
    row = db.execute(
        "SELECT count(*) FROM log.conversations WHERE ip_hash = %s",
        (hash_ip("testclient", key),),
    ).fetchone()
    assert row is not None
    return int(row[0])


@pytest.mark.db
def test_simultaneous_sessions_cannot_pass_the_per_ip_cap(
    db: psycopg.Connection, fresh_db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _hold_after_check(monkeypatch, "check_session_caps")
    key = f"race-{uuid.uuid4().hex}"
    caps = Caps(sessions_per_ip=1, sessions_total=WIDE)
    with _api(fresh_db, ScriptedChatModel(replies=[]), caps, key) as api:
        assert _two_at_once(api, lambda: _new_session(api)) == [200, 429]
    assert _sessions_for(db, key) == 1


@pytest.mark.db
def test_simultaneous_sessions_cannot_pass_the_total_cap(
    db: psycopg.Connection, fresh_db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _hold_after_check(monkeypatch, "check_session_caps")
    before = _live_sessions(db)
    caps = Caps(sessions_per_ip=WIDE, sessions_total=before + 1)
    with _api(fresh_db, ScriptedChatModel(replies=[]), caps) as api:
        assert _two_at_once(api, lambda: _new_session(api)) == [200, 429]
    assert _live_sessions(db) == before + 1


@pytest.mark.db
def test_session_refused_by_a_cap_leaves_no_rows(db: psycopg.Connection, fresh_db: str) -> None:
    caps = Caps(sessions_per_ip=WIDE, sessions_total=_live_sessions(db))
    with _api(fresh_db, ScriptedChatModel(replies=[]), caps) as api:
        conversations = _conversations(db)
        sessions = db.execute("SELECT count(*) FROM store.sessions").fetchone()
        assert _new_session(api) == 429
        assert _conversations(db) == conversations
        assert db.execute("SELECT count(*) FROM store.sessions").fetchone() == sessions


def _user_rows_for(db: psycopg.Connection, key: str) -> int:
    row = db.execute(
        "SELECT count(*) FROM log.messages m JOIN log.conversations c"
        " ON c.id = m.conversation_id WHERE m.role = 'user' AND c.ip_hash = %s",
        (hash_ip("testclient", key),),
    ).fetchone()
    assert row is not None
    return int(row[0])


def _chat(api: TestClient, headers: dict[str, str]) -> Callable[[], int]:
    def send() -> int:
        response = api.post("/api/chat", headers=headers, json={"text": "Hello"})
        return response.status_code

    return send


def _two_messages_at_once(api: TestClient) -> list[int]:
    a, b = start(api), start(api)  # one after the other: only the messages race
    futures = [run_in_thread(_chat(api, a)), run_in_thread(_chat(api, b))]
    return sorted(f.result(timeout=30) for f in futures)


def _replies(turns: int) -> list[Any]:
    return [AIMessage("orders"), AIMessage("Hi.")] * turns


@pytest.mark.db
def test_simultaneous_messages_cannot_pass_the_per_ip_cap(
    db: psycopg.Connection, fresh_db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _hold_after_check(monkeypatch, "check_caps")
    key = f"race-{uuid.uuid4().hex}"
    caps = Caps(per_session=WIDE, per_ip=1, total=WIDE, sessions_per_ip=WIDE, sessions_total=WIDE)
    with _api(fresh_db, ScriptedChatModel(replies=_replies(2)), caps, key) as api:
        assert _two_messages_at_once(api) == [200, 429]
    assert _user_rows_for(db, key) == 1


@pytest.mark.db
def test_simultaneous_messages_cannot_pass_the_total_cap(
    db: psycopg.Connection, fresh_db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _hold_after_check(monkeypatch, "check_caps")
    before = _live_total(db)
    caps = Caps(
        per_session=WIDE, per_ip=WIDE, total=before + 1, sessions_per_ip=WIDE, sessions_total=WIDE
    )
    with _api(fresh_db, ScriptedChatModel(replies=_replies(2)), caps) as api:
        assert _two_messages_at_once(api) == [200, 429]
    assert _live_total(db) == before + 1


class _HeldModel(ScriptedChatModel):
    """Every call waits until the test opens the gate; `entered` says one is waiting."""

    gate: Any
    entered: Any

    def _generate(self, *args: Any, **kwargs: Any) -> Any:
        self.entered.set()
        assert self.gate.wait(10), "the test never opened the gate"
        return super()._generate(*args, **kwargs)


@pytest.mark.db
def test_cap_lock_is_released_before_the_model_answers(fresh_db: str) -> None:
    # Visitor A's turn waits in the model; visitor B's message must not wait behind it.
    caps = Caps(
        per_session=WIDE, per_ip=WIDE, total=WIDE, sessions_per_ip=WIDE, sessions_total=WIDE
    )
    held = _HeldModel(replies=_replies(1), gate=threading.Event(), entered=threading.Event())
    with (
        _api(fresh_db, held, caps) as api_a,
        _api(fresh_db, ScriptedChatModel(replies=_replies(1)), caps) as api_b,
    ):
        a = run_in_thread(_chat(api_a, start(api_a)))
        assert held.entered.wait(10)
        b = run_in_thread(_chat(api_b, start(api_b)))
        b_in_time: int | None = None
        try:
            b_in_time = b.result(timeout=5)
        except TimeoutError:  # B is stuck behind A: let both finish, then fail
            pass
        finally:
            held.gate.set()
        assert a.result(timeout=30) == 200
        b.result(timeout=30)  # both requests end before the test clients close
    assert b_in_time == 200, "visitor B's message waited for visitor A's model call"


@pytest.mark.db
@pytest.mark.parametrize("case", ["normal", "over-a-cap", "turn-raises"])
def test_no_cap_lock_is_left_held(
    fresh_db: str, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    # Read on the request's own connection just before the turn lock is released, the
    # last thing the route does: the cap lock must already be gone (Review Focus 1, 3, 6).
    from support.api import customer

    held_at_end: list[int] = []
    unlock_turn = customer._unlock  # pyright: ignore[reportPrivateUsage]

    def checked_unlock(conn: psycopg.Connection, conversation_id: int) -> None:
        row = conn.execute(
            "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND classid = 7"
            " AND objsubid = 2 AND pid = pg_backend_pid()"
        ).fetchone()
        assert row is not None
        held_at_end.append(int(row[0]))
        unlock_turn(conn, conversation_id)

    monkeypatch.setattr(customer, "_unlock", checked_unlock)
    if case == "turn-raises":

        def fail(*args: Any, **kwargs: Any) -> Any:
            raise RuntimeError("before the message is saved")

        monkeypatch.setattr(customer, "run_turn", fail)
    per_session = 0 if case == "over-a-cap" else WIDE
    caps = Caps(
        per_session=per_session, per_ip=WIDE, total=WIDE, sessions_per_ip=WIDE, sessions_total=WIDE
    )
    with _api(fresh_db, ScriptedChatModel(replies=_replies(1)), caps) as api:
        status = _chat(api, start(api))()
    # An exception before the save is unconfirmed and must enter the browser's retry flow.
    assert status == {"normal": 200, "over-a-cap": 429, "turn-raises": 503}[case]
    assert held_at_end == [0]


@pytest.mark.db
@pytest.mark.parametrize("default", STRICTER_DEFAULTS)
def test_session_cap_sees_a_session_committed_while_it_waited(
    db: psycopg.Connection, db2: psycopg.Connection, default: str
) -> None:
    # D25 final review, Important 1. B waits on the session-cap lock while A inserts a
    # session and commits. Under REPEATABLE READ, B's snapshot would be taken by its
    # first statement, before the wait, and miss A's row; start_session sets READ
    # COMMITTED first, as the money rules do (M3).
    set_default_isolation(db2, default)
    ip_hash = hash_ip("203.0.113.7", f"iso-{uuid.uuid4().hex}")
    caps = Caps(sessions_per_ip=1, sessions_total=WIDE)

    def second() -> str:
        return start_session(
            db2, 1, architecture="router", ip_hash=ip_hash, now=STORE_NOW, caps=caps
        )

    with db.transaction():
        db.execute("SELECT pg_advisory_xact_lock(%s, %s)", (CAP_LOCK, SESSION_CAPS))
        waiting = run_in_thread(second)
        wait_until_blocked(db, db2.info.backend_pid)
        create_conversation(db, 1, architecture="router", ip_hash=ip_hash)
    with pytest.raises(CapReached):
        waiting.result(timeout=5)
