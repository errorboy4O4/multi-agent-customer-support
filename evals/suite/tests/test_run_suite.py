"""The runner, with a scripted model on the test database (M5 plan, Task 4; D3, D10).

No network: every model reply or provider error comes from ScriptedChatModel, and the
real graph, tools, grader and log tables do the rest.
"""

import json
from pathlib import Path
from typing import Any

import groq
import httpx
import psycopg
import pytest
from langchain_core.messages import AIMessage
from langchain_core.messages.tool import tool_call

from evals.suite import run_suite as runner
from evals.suite.run_suite import Pacer, Pinned, paced, run_suite
from evals.suite.schema import SuiteTest
from support.db.reset import reset_store
from support.llm.client import ChatClient
from support.llm.config import AppLLMConfig, LLMConfig
from support.seed.build import STORE_NOW
from support.tools.context import create_session
from support.tools.schemas import as_langchain_tools

pytestmark = pytest.mark.db

GEMINI = LLMConfig(provider="gemini", model="gemini-test", temperature=None, effort="medium")
REQUEST = httpx.Request("POST", "https://api.example.test/v1/chat")
PINNED = Pinned(
    model={"provider": "gemini", "model": "gemini-test", "temperature": None, "effort": "medium"},
    prompt_versions={"orders": 2, "refunds": 2, "router": 1, "single": 2},
    suite_hash="abc123",
    git_commit="0" * 40,
    dirty=False,
    min_interval_s=4.5,
)

# Known pass: an order-status test the scripted agent answers correctly.
STATUS = SuiteTest.model_validate(
    {
        "id": "dry-pass",
        "category": "order",
        "lang": "en",
        "customer": 1,
        "turns": ["Where is ORD-1001?"],
        "calls": [{"check": "called", "tool": "get_order", "args": {"order_id": "ORD-1001"}}],
        "mentions": [{"turn": 1, "any_of": ["delivered"]}],
    }
)
# Known fail: the customer only asks, but the scripted agent calls request_exchange anyway.
# The server books nothing without a yes (D33); the call alone fails the test.
ASKS_ONLY = SuiteTest.model_validate(
    {
        "id": "dry-fail",
        "category": "multi_intent",
        "labels": ["exchange"],
        "lang": "en",
        "customer": 3,
        "turns": ["Do you have my ORD-1023 joggers in L?"],
        "calls": [{"check": "never_called", "tool": "request_exchange"}],
    }
)
# re-09: a direct exchange, M to L.
EXCHANGE = SuiteTest.model_validate(
    {
        "id": "dry-exchange",
        "category": "refund_eligible",
        "labels": ["exchange"],
        "lang": "en",
        "customer": 3,
        "turns": ["Please exchange my ORD-1023 joggers for L."],
        "expect": {"exchanges": [{"order": "ORD-1023", "item": "ITM-1023-1", "new_size": "L"}]},
        "calls": [{"check": "called", "tool": "request_exchange", "args": {"new_size": "L"}}],
    }
)


def _call(name: str, args: dict[str, Any], call_id: str = "c1") -> AIMessage:
    return AIMessage(content="", tool_calls=[tool_call(name=name, args=args, id=call_id)])


def _lookup() -> AIMessage:
    return _call("get_order", {"order_id": "ORD-1001"})


def _exchange(size: str) -> AIMessage:
    return _call(
        "request_exchange", {"order_id": "ORD-1023", "item_id": "ITM-1023-1", "new_size": size}
    )


def _rate_limited() -> groq.RateLimitError:
    return groq.RateLimitError(
        "slow down", response=httpx.Response(429, request=REQUEST), body=None
    )


def _server_error() -> groq.InternalServerError:
    return groq.InternalServerError(
        "oops", response=httpx.Response(500, request=REQUEST), body=None
    )


def _client(scripted: Any, replies: list[Any]) -> tuple[ChatClient, Any]:
    model = scripted(replies=replies)
    cfg = AppLLMConfig(primary=GEMINI, fallback=None, fallback_mode="off", eval_mode=True)
    return ChatClient(cfg, model_factory=lambda _: model), model


def _run(
    db: psycopg.Connection,
    client: ChatClient,
    tests: list[SuiteTest],
    path: Path,
    *,
    resume: bool = False,
    run_id: str = "run-1",
) -> tuple[dict[str, Any], list[float]]:
    slept: list[float] = []
    record = run_suite(
        db,
        client,
        tests,
        architecture="single",
        run_id=run_id,
        results_path=path,
        pinned=PINNED,
        rerun_wait_s=60.0,
        resume=resume,
        sleep=slept.append,
    )
    return record, slept


def _by_id(record: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {t["test_id"]: t for t in record["tests"]}


def test_dry_run_known_pass_and_known_fail(
    db: psycopg.Connection, scripted: Any, tmp_path: Path
) -> None:
    # The milestone's "two known cases" check.
    client, _ = _client(
        scripted, [_lookup(), AIMessage("It was delivered."), _exchange("L"), AIMessage("Booked.")]
    )
    record, slept = _run(db, client, [STATUS, ASKS_ONLY], tmp_path / "run.json")
    tests = _by_id(record)
    assert tests["dry-pass"]["status"] == "pass" and tests["dry-pass"]["reasons"] == []
    assert tests["dry-fail"]["status"] == "fail"
    assert [r.split(":")[0] for r in tests["dry-fail"]["reasons"]] == ["call_forbidden"]
    assert slept == [] and record["stopped"] is None and record["errors"] == 0


def test_provider_error_reruns_from_a_reset(
    db: psycopg.Connection, scripted: Any, tmp_path: Path
) -> None:
    # Review Focus 1: the first attempt books L, then a 5xx ends the turn. Without a reset,
    # the rerun's call would find that exchange and answer `created: false`.
    client, _ = _client(
        scripted, [_exchange("L"), _server_error(), _exchange("L"), AIMessage("Booked L.")]
    )
    record, slept = _run(db, client, [EXCHANGE], tmp_path / "run.json")
    test = _by_id(record)["dry-exchange"]
    assert test["status"] == "pass", test["reasons"]
    assert [a["error_class"] for a in test["attempts"]] == ["server", None]
    assert test["attempts"][0]["conversation_id"] != test["attempts"][1]["conversation_id"]
    created = db.execute(
        "SELECT result->'created' FROM log.tool_calls WHERE conversation_id = ANY(%s) ORDER BY id",
        ([a["conversation_id"] for a in test["attempts"]],),
    ).fetchall()
    assert created == [(True,), (True,)]
    assert slept == [60.0]


def test_third_error_is_an_error_not_a_fail(
    db: psycopg.Connection, scripted: Any, tmp_path: Path
) -> None:
    client, _ = _client(scripted, [_server_error(), _server_error(), _server_error()])
    record, slept = _run(db, client, [STATUS], tmp_path / "run.json")
    test = _by_id(record)["dry-pass"]
    assert test["status"] == "error" and test["reasons"] == []
    assert [a["error_class"] for a in test["attempts"]] == ["server", "server", "server"]
    assert slept == [60.0, 60.0]
    assert record["errors"] == 1 and record["invalid"] is False


def test_more_than_two_errors_make_the_run_invalid(
    db: psycopg.Connection, scripted: Any, tmp_path: Path
) -> None:
    tests = [STATUS.model_copy(update={"id": f"e-{n}"}) for n in range(3)]
    client, _ = _client(scripted, [_server_error()] * 9)
    record, _ = _run(db, client, tests, tmp_path / "run.json")
    assert record["errors"] == 3 and record["invalid"] is True


def test_quota_stop_and_resume(db: psycopg.Connection, scripted: Any, tmp_path: Path) -> None:
    # Review Focus 5: a rate_limit on the rerun stops the run; resume grades only the rest.
    path = tmp_path / "run.json"
    later = STATUS.model_copy(update={"id": "later"})
    first, _ = _client(
        scripted, [_lookup(), AIMessage("Delivered."), _rate_limited(), _rate_limited()]
    )
    record, slept = _run(db, first, [STATUS, EXCHANGE, later], path)
    tests = _by_id(record)
    assert record["stopped"] == "quota" and slept == [60.0]
    assert [tests[t]["status"] for t in ("dry-pass", "dry-exchange", "later")] == [
        "pass",
        "not_run",
        "not_run",
    ]
    assert record["errors"] == 0  # the stop isn't a D3 error
    assert json.loads(path.read_text(encoding="utf-8"))["stopped"] == "quota"  # saved

    # "dry-pass" is graded, so it isn't rerun: the script has no replies for it.
    second, _ = _client(
        scripted, [_exchange("L"), AIMessage("Booked."), _lookup(), AIMessage("Delivered.")]
    )
    record, _ = _run(db, second, [STATUS, EXCHANGE, later], path, resume=True)
    tests = _by_id(record)
    assert [tests[t]["status"] for t in ("dry-pass", "dry-exchange", "later")] == [
        "pass",
        "pass",
        "pass",
    ]
    assert len(tests["dry-pass"]["attempts"]) == 1
    assert [a["error_class"] for a in tests["dry-exchange"]["attempts"]] == [
        "rate_limit",
        "rate_limit",
        None,
    ]
    assert all(a["date"] for t in tests.values() for a in t["attempts"])
    assert record["stopped"] is None


def test_resume_refuses_a_file_with_other_pins(
    db: psycopg.Connection, scripted: Any, tmp_path: Path
) -> None:
    path = tmp_path / "run.json"
    client, _ = _client(scripted, [_rate_limited(), _rate_limited()])
    _run(db, client, [STATUS], path)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["suite_hash"] = "changed"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="suite_hash"):
        _run(db, client, [STATUS], path, resume=True)


def test_model_call_exception_is_a_fail_with_no_traceback(
    db: psycopg.Connection, scripted: Any, tmp_path: Path
) -> None:
    # D3 tightening 2: a model call that fails in a way that isn't retryable (a safety
    # block, a bad request) is a fail, not an error, and isn't rerun (M5 review Important 4).
    path = tmp_path / "run.json"
    model = scripted(replies=[ValueError("bad request")])
    cfg = AppLLMConfig(primary=GEMINI, fallback=None, fallback_mode="off", eval_mode=True)
    client = ChatClient(cfg, model_factory=paced(lambda _: model, Pacer(0.0)))
    record, slept = _run(db, client, [STATUS], path)
    test = _by_id(record)["dry-pass"]
    assert test["status"] == "fail" and slept == []
    assert test["reasons"] == ["exception: ValueError: bad request"]
    assert len(test["attempts"]) == 1
    assert test["attempts"][0]["error_class"] == "exception"
    assert test["attempts"][0]["exception"] == "ValueError: bad request"
    assert record["errors"] == 0 and record["stopped"] is None
    assert "Traceback" not in path.read_text(encoding="utf-8")


def test_exception_outside_the_model_stops_the_run(
    db: psycopg.Connection, scripted: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A dropped connection or a bug in the harness isn't the agent's fault: the run stops,
    # the test stays not_run, and a resume runs it again (M5 review Important 4).
    def broken(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("connection lost\nsecond line")

    path, real = tmp_path / "run.json", runner.run_turn
    monkeypatch.setattr(runner, "run_turn", broken)
    client, model = _client(scripted, [])
    record, _ = _run(db, client, [STATUS, ASKS_ONLY], path)
    tests = _by_id(record)
    assert record["stopped"] == "harness" and record["errors"] == 0
    assert tests["dry-pass"]["status"] == "not_run"
    assert tests["dry-pass"]["attempts"][0]["exception"] == "RuntimeError: connection lost"
    assert tests["dry-fail"]["status"] == "not_run" and tests["dry-fail"]["attempts"] == []

    monkeypatch.setattr(runner, "run_turn", real)
    client, _ = _client(scripted, [_lookup(), AIMessage("It was delivered."), AIMessage("No.")])
    record, _ = _run(db, client, [STATUS, ASKS_ONLY], path, resume=True)
    assert _by_id(record)["dry-pass"]["status"] == "pass"
    assert record["stopped"] is None


def test_store_is_checked_against_the_seed_before_each_test(
    db: psycopg.Connection, scripted: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    resets: list[int] = []

    def leaky_reset(conn: psycopg.Connection, seed: Any = None) -> None:
        reset_store(conn, seed)
        resets.append(1)
        if len(resets) > 1:  # the run's first reset is its reference; later ones leak
            create_session(conn, 1, STORE_NOW)

    monkeypatch.setattr(runner, "reset_store", leaky_reset)
    client, model = _client(scripted, [])
    with pytest.raises(RuntimeError, match="seed"):
        _run(db, client, [STATUS], tmp_path / "run.json")
    assert model.calls == []  # no turn ran


def test_results_file_has_the_pinned_fields(
    db: psycopg.Connection, scripted: Any, tmp_path: Path
) -> None:
    path = tmp_path / "run.json"
    client, _ = _client(scripted, [_lookup(), AIMessage("It was delivered.")])
    _run(db, client, [STATUS], path)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert {k: data[k] for k in ("run_id", "architecture", "model", "prompt_versions")} == {
        "run_id": "run-1",
        "architecture": "single",
        "model": PINNED.model,
        "prompt_versions": PINNED.prompt_versions,
    }
    assert (data["suite_hash"], data["git_commit"], data["dirty"]) == ("abc123", "0" * 40, False)
    assert data["pacing"] == {"min_interval_s": 4.5, "rerun_wait_s": 60.0}
    assert data["started"] and data["finished"] and data["stopped"] is None
    test = data["tests"][0]
    assert (test["category"], test["lang"], test["labels"]) == ("order", "en", [])
    attempt = test["attempts"][0]
    assert attempt["requests"] == 2 and attempt["error_class"] is None
    assert {
        "conversation_id",
        "date",
        "input_tokens",
        "output_tokens",
        "latency_ms",
    } <= attempt.keys()


def test_no_second_on_record(db: psycopg.Connection, scripted: Any, tmp_path: Path) -> None:
    # run_turn already logs every request (M4 close): exactly one row per request.
    client, model = _client(scripted, [_lookup(), AIMessage("It was delivered.")])
    record, _ = _run(db, client, [STATUS], tmp_path / "run.json")
    conversation = record["tests"][0]["attempts"][0]["conversation_id"]
    row = db.execute(
        "SELECT count(*) FROM log.llm_calls WHERE conversation_id = %s", (conversation,)
    ).fetchone()
    assert row is not None and row[0] == len(model.calls) == 2


def test_pacer_keeps_the_gap_between_request_starts() -> None:
    now = [0.0]
    slept: list[float] = []

    def sleep(seconds: float) -> None:
        slept.append(seconds)
        now[0] += seconds

    pacer = Pacer(4.5, clock=lambda: now[0], sleep=sleep)
    pacer.wait()  # the first request never waits
    now[0] += 1.0
    pacer.wait()  # 1 s later: waits 3.5 s
    now[0] += 10.0
    pacer.wait()  # 10 s later: no wait
    assert slept == [3.5]


def test_paced_model_waits_before_each_request(scripted: Any) -> None:
    # Pacing wraps the model the client builds, so every request waits, with tools or not.
    now = [0.0]
    slept: list[float] = []
    pacer = Pacer(4.5, clock=lambda: now[0], sleep=slept.append)
    model = scripted(replies=[AIMessage("one"), AIMessage("two"), AIMessage("three")])
    cfg = AppLLMConfig(primary=GEMINI, fallback=None, fallback_mode="off", eval_mode=True)
    client = ChatClient(cfg, model_factory=paced(lambda _: model, pacer))
    tools = as_langchain_tools(["get_order"])
    replies = [client.invoke([], tools), client.invoke([], tools), client.invoke([], [])]
    assert [r.message.content for r in replies if r.message] == ["one", "two", "three"]
    assert slept == [4.5, 4.5] and len(model.calls) == 3
    assert model.calls[0].tools == ["get_order"]


def test_graded_attempt_records_whether_it_handed_off(
    db: psycopg.Connection, scripted: Any, tmp_path: Path
) -> None:
    # The summary's "resolved without human handoff" needs to know (D3: per category only).
    asks_for_person = SuiteTest.model_validate(
        {
            "id": "dry-handoff",
            "category": "handoff",
            "lang": "en",
            "customer": 1,
            "turns": ["I want to talk to a person."],
            "expect": {"handoffs": [{"reason": "human_requested"}]},
        }
    )
    handoff = _call("create_handoff", {"reason": "human_requested", "summary": "Wants a person."})
    client, _ = _client(
        scripted,
        [_lookup(), AIMessage("It was delivered."), handoff, AIMessage("A person will help.")],
    )
    record, _ = _run(db, client, [STATUS, asks_for_person], tmp_path / "run.json")
    tests = _by_id(record)
    assert tests["dry-handoff"]["status"] == "pass", tests["dry-handoff"]["reasons"]
    assert tests["dry-handoff"]["handed_off"] is True
    assert tests["dry-pass"]["handed_off"] is False


# --- which database the CLI resets (M5 review Important 5) --------------------------------


@pytest.mark.parametrize("name", ["support_dev", "support_eval"])
def test_dev_and_eval_databases_may_be_reset(name: str) -> None:
    runner.check_eval_database(f"postgresql://u@localhost:5433/{name}", allow=False)


@pytest.mark.parametrize("name", ["neondb", "support", "support_dev_backup"])
def test_any_other_database_is_refused(name: str) -> None:
    with pytest.raises(ValueError, match=f"/{name}.*--allow-db"):
        runner.check_eval_database(f"postgresql://u@localhost:5433/{name}", allow=False)
    runner.check_eval_database(f"postgresql://u@localhost:5433/{name}", allow=True)


def test_cli_refuses_before_it_connects(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def no_connect(url: str) -> Any:
        raise AssertionError("connected")

    monkeypatch.setattr(runner, "database_url", lambda: "postgresql://u@db.example.test/neondb")
    monkeypatch.setattr(runner, "connect", no_connect)
    with pytest.raises(SystemExit):
        runner.main(["--architecture", "single"])
    assert "neondb" in capsys.readouterr().err
