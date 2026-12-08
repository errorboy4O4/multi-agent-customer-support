"""Runs the 50 tests against one architecture and writes one results file (M5 plan, Task 4).

    uv run --project backend python evals/suite/run_suite.py --architecture router|single
        [--only ID ...] [--resume RUN_ID]

For each test, in file order (D3 pins the order): reset the store to the seed and check
it against the run's reference hashes (D10), open a new conversation tagged with run_id
and test_id, send every scripted turn through run_turn, then grade (grade.py).

Errors (D3 tightening 2; decision 6):
- A turn ending in provider_error (429, 5xx, timeout, connection) is an error: the test is
  rerun from a reset, after `rerun_wait_s`, at most twice. Only the last attempt is
  graded; every attempt stays in the logs under the run_id.
- A rate_limit on a rerun means the daily quota is probably gone: the run stops and saves
  (`stopped: quota`). --resume RUN_ID continues with the tests not yet graded.
- Any other exception from run_turn, with no rerun (it would happen the same way again),
  recorded as its type and message, never a traceback (M4 review, Minor 6):
  - raised by the model call (a safety block, a bad request): a fail with reason
    `exception`, since D3 counts a model failure with no usable answer as a fail;
  - raised anywhere else (a dropped connection, a harness bug): the run stops and saves
    (`stopped: harness`) with the test not_run, so --resume runs it again
    (M5 review Important 4).
- More than 2 errors make the run invalid (D3).

The results file is rewritten after every test, so a stopped run loses nothing. It holds
no secrets and no connection string. Requests and tokens come from log.llm_calls, which
run_turn already writes: the runner adds no second on_record (M4 close).

Eval mode only: one pinned model, no fallback (D3 tightening 4). Pacing wraps the chat
model the client builds, so every request starts at least `min_interval_s` after the last.
"""

import argparse
import json
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, get_args

import psycopg
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import Runnable, RunnableConfig, RunnableLambda
from psycopg.conninfo import conninfo_to_dict
from pydantic import ConfigDict

if __package__ in (None, ""):  # run as a script: put the repo root on the path
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from evals.suite.grade import grade  # noqa: E402
from evals.suite.schema import TESTS_FILE, SuiteTest, load_tests, suite_hash  # noqa: E402
from support.agents.spec import PromptAgent, load_prompt  # noqa: E402
from support.agents.turn import run_turn  # noqa: E402
from support.db.connection import connect, database_url, describe_target  # noqa: E402
from support.db.conversations import Architecture, create_conversation  # noqa: E402
from support.db.reset import reset_store, table_hashes  # noqa: E402
from support.llm.client import ChatClient  # noqa: E402
from support.llm.config import LLMConfig, load_app_config  # noqa: E402
from support.llm.wrapper import get_chat_model  # noqa: E402
from support.seed.build import STORE_NOW, Seed, build_seed  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
RESULTS_DIR = REPO / "evals" / "results" / "suite"
MAX_RERUNS = 2  # D3 tightening 2
MAX_ERRORS = 2  # more than this and the run is invalid (D3)
GRADED = ("pass", "fail", "error")
RunRecord = dict[str, Any]


@dataclass(frozen=True)
class Pinned:
    """What every results file pins (Global Constraints; M1 item 4). A resumed run must
    match all of it."""

    model: dict[str, Any]  # provider, model, temperature, effort
    prompt_versions: dict[str, int]
    suite_hash: str
    git_commit: str
    dirty: bool
    min_interval_s: float


# --- pacing ----------------------------------------------------------------------------


class Pacer:
    """Keeps at least `min_interval_s` between the starts of two requests."""

    def __init__(
        self,
        min_interval_s: float,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.min_interval_s = min_interval_s
        self._clock, self._sleep = clock, sleep
        self._last: float | None = None

    def wait(self) -> None:
        if self._last is not None:
            gap = self._clock() - self._last
            if gap < self.min_interval_s:
                self._sleep(self.min_interval_s - gap)
        self._last = self._clock()


# Added to an exception the model call itself raised, so the runner can tell a model
# failure (a fail, D3) from a harness failure (the run stops) (M5 review Important 4).
MODEL_CALL_NOTE = "eval: raised by the model call"


def _marked(call: Callable[[], AIMessage]) -> AIMessage:
    try:
        return call()
    except Exception as exc:
        exc.add_note(MODEL_CALL_NOTE)
        raise


def _from_model_call(exc: BaseException) -> bool:
    seen: set[int] = set()
    link: BaseException | None = exc
    while link is not None and id(link) not in seen:
        if MODEL_CALL_NOTE in getattr(link, "__notes__", ()):
            return True
        seen.add(id(link))
        link = link.__cause__ or link.__context__
    return False


class _PacedModel(BaseChatModel):
    """A chat model whose every request waits for the pacer first, with tools bound or not.
    An exception from the request is marked as the model call's (MODEL_CALL_NOTE)."""

    model_config = ConfigDict(arbitrary_types_allowed=True)
    inner: BaseChatModel
    pacer: Pacer

    @property
    def _llm_type(self) -> str:
        return f"paced-{self.inner._llm_type}"

    def bind_tools(
        self, tools: Sequence[Any], *, tool_choice: str | None = None, **kwargs: Any
    ) -> Runnable[Any, AIMessage]:
        bound = self.inner.bind_tools(tools, tool_choice=tool_choice, **kwargs)

        def request(value: Any, config: RunnableConfig) -> AIMessage:
            self.pacer.wait()
            return _marked(lambda: bound.invoke(value, config))

        return RunnableLambda(request)

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        self.pacer.wait()
        message = _marked(lambda: self.inner.invoke(messages, stop=stop, **kwargs))
        return ChatResult(generations=[ChatGeneration(message=message)])


def paced(
    factory: Callable[[LLMConfig], BaseChatModel], pacer: Pacer
) -> Callable[[LLMConfig], BaseChatModel]:
    """A model_factory for ChatClient whose models wait for `pacer` before each request."""
    return lambda cfg: _PacedModel(inner=factory(cfg), pacer=pacer)


# --- the run ---------------------------------------------------------------------------


def run_suite(
    conn: psycopg.Connection,
    client: ChatClient,
    tests: list[SuiteTest],
    *,
    architecture: Architecture,
    run_id: str,
    results_path: Path,
    pinned: Pinned,
    rerun_wait_s: float = 60.0,
    resume: bool = False,
    sleep: Callable[[float], None] = time.sleep,
    seed: Seed | None = None,
) -> RunRecord:
    """Run the tests and write the results file; returns what it wrote.

    `conn` must be an autocommit connection (run_tool requires one). Raises RuntimeError
    if the store doesn't match the seed after a reset: a harness fault, not a test result.
    """
    seed = seed or build_seed()
    header = {
        "run_id": run_id,
        "architecture": architecture,
        "model": pinned.model,
        "prompt_versions": pinned.prompt_versions,
        "suite_hash": pinned.suite_hash,
        "git_commit": pinned.git_commit,
        "dirty": pinned.dirty,
        "pacing": {"min_interval_s": pinned.min_interval_s, "rerun_wait_s": rerun_wait_s},
    }
    if resume:
        record: RunRecord = json.loads(results_path.read_text(encoding="utf-8"))
        changed = [k for k, v in header.items() if record.get(k) != v]
        if changed:
            raise ValueError(f"can't resume {run_id}: these pins changed: {', '.join(changed)}")
    else:
        record = {**header, "started": _now(), "finished": None, "stopped": None, "tests": []}
    by_id = {t["test_id"]: t for t in record["tests"]}
    for test in tests:
        by_id.setdefault(test.id, _blank(test))
    record["tests"] = [by_id[t.id] for t in tests] + [
        t for t in record["tests"] if t["test_id"] not in {x.id for x in tests}
    ]
    record["stopped"] = None

    reset_store(conn, seed)
    reference = table_hashes(conn)
    for test in tests:
        entry = by_id[test.id]
        if entry["status"] in GRADED:
            continue
        stopped = _run_test(
            conn, client, test, entry, architecture, run_id, seed, reference, rerun_wait_s, sleep
        )
        _save(record, results_path)
        if stopped:
            record["stopped"] = stopped
            break
    record["finished"] = _now()
    _save(record, results_path)
    return record


def _run_test(
    conn: psycopg.Connection,
    client: ChatClient,
    test: SuiteTest,
    entry: dict[str, Any],
    architecture: Architecture,
    run_id: str,
    seed: Seed,
    reference: dict[str, str],
    rerun_wait_s: float,
    sleep: Callable[[float], None],
) -> str | None:
    """Run one test, with reruns; fills `entry`. Returns why the run must stop ("quota",
    "harness"), or None."""
    for attempt in range(1 + MAX_RERUNS):
        if attempt:
            sleep(rerun_wait_s)
        reset_store(conn, seed)
        if table_hashes(conn) != reference:
            raise RuntimeError("the store doesn't match the seed after a reset")
        conversation = create_conversation(
            conn, test.customer, run_id=run_id, test_id=test.id, architecture=architecture
        )
        error, exception = _play(conn, client, test, conversation)
        if error == "harness":  # not the agent's fault, and the DB may be gone: no usage
            entry["attempts"].append(
                {
                    "conversation_id": conversation,
                    "date": _now(),
                    "error_class": error,
                    "exception": exception,
                }
            )
            entry["status"] = "not_run"  # resume runs it again
            return "harness"
        entry["attempts"].append(
            {
                "conversation_id": conversation,
                "date": _now(),
                "error_class": error,
                **({"exception": exception} if exception else {}),
                **_usage(conn, conversation),
            }
        )
        if error is None:
            result = grade(conn, test, conversation, seed)
            entry.update(
                status="pass" if result.passed else "fail",
                reasons=result.reasons,
                flags=result.flags,
                handed_off=_handed_off(conn, conversation),
            )
            return None
        if error == "exception":  # D3: a model failure with no usable answer is a fail
            entry.update(
                status="fail",
                reasons=[f"exception: {exception}"],
                flags=[],
                handed_off=_handed_off(conn, conversation),
            )
            return None
        if error == "rate_limit" and attempt > 0:
            entry["status"] = "not_run"  # the quota, not the test: resume runs it again
            return "quota"
    entry["status"] = "error"
    return None


def _play(
    conn: psycopg.Connection, client: ChatClient, test: SuiteTest, conversation: int
) -> tuple[str | None, str | None]:
    """Send every turn. Returns (error class, exception text): (None, None) when the
    script finished."""
    for text in test.turns:
        try:
            result = run_turn(
                conn,
                client,
                conversation_id=conversation,
                customer_id=test.customer,
                text=text,
                now=STORE_NOW,
            )
        except Exception as exc:  # not retryable: recorded, never re-raised
            first_line = (str(exc).splitlines() or [""])[0][:300]
            kind = "exception" if _from_model_call(exc) else "harness"
            return kind, f"{type(exc).__name__}: {first_line}"
        if result.outcome == "provider_error":
            row = conn.execute(
                "SELECT error_class FROM log.llm_calls WHERE conversation_id = %s"
                " AND error_class IS NOT NULL ORDER BY id DESC LIMIT 1",
                (conversation,),
            ).fetchone()
            return (row[0] if row else "server"), None
    return None, None


def _usage(conn: psycopg.Connection, conversation: int) -> dict[str, Any]:
    """Requests, tokens and latency for one attempt, from log.llm_calls. Missing token
    counts are counted, never taken as 0 (D8)."""
    row = conn.execute(
        "SELECT count(*), sum(input_tokens), sum(output_tokens),"
        " count(*) FILTER (WHERE input_tokens IS NULL OR output_tokens IS NULL),"
        " coalesce(sum(latency_ms), 0)"
        " FROM log.llm_calls WHERE conversation_id = %s",
        (conversation,),
    ).fetchone()
    assert row is not None
    requests, input_tokens, output_tokens, missing, latency = row
    return {
        "requests": requests,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "tokens_missing": missing,
        "latency_ms": round(float(latency), 1),
    }


def _handed_off(conn: psycopg.Connection, conversation: int) -> bool:
    """Whether the attempt created a handoff: the summary's "resolved without human handoff"."""
    row = conn.execute(
        "SELECT EXISTS (SELECT 1 FROM store.handoffs WHERE conversation_id = %s)", (conversation,)
    ).fetchone()
    assert row is not None
    return bool(row[0])


def _blank(test: SuiteTest) -> dict[str, Any]:
    return {
        "test_id": test.id,
        "category": test.category,
        "lang": test.lang,
        "labels": list(test.labels),
        "status": "not_run",
        "reasons": [],
        "flags": [],
        "handed_off": None,  # set when graded: did the graded attempt hand off?
        "attempts": [],
    }


def _save(record: RunRecord, path: Path) -> None:
    errors = sum(t["status"] == "error" for t in record["tests"])
    record["errors"], record["invalid"] = errors, errors > MAX_ERRORS
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


# --- the command -----------------------------------------------------------------------


def current_pins(llm: LLMConfig, min_interval_s: float) -> Pinned:
    def git(*args: str) -> str:
        return subprocess.run(
            ["git", *args], cwd=REPO, capture_output=True, text=True, check=True
        ).stdout.strip()

    return Pinned(
        model={k: v for k, v in asdict(llm).items()},
        prompt_versions={a: load_prompt(a).version for a in get_args(PromptAgent)},
        suite_hash=suite_hash(TESTS_FILE),
        git_commit=git("rev-parse", "HEAD"),
        # Results files are written during the run, so they don't make it dirty.
        dirty=bool(git("status", "--porcelain", "--", ".", ":(exclude)evals/results")),
        min_interval_s=min_interval_s,
    )


EVAL_DATABASE_SUFFIXES = ("_dev", "_eval")


def check_eval_database(url: str, *, allow: bool) -> None:
    """Every test resets store.*, so refuse a database not named for it, such as the demo's,
    unless `allow` (M5 review Important 5). Names the target, never the password."""
    dbname = str(conninfo_to_dict(url).get("dbname") or "")
    if not allow and not dbname.endswith(EVAL_DATABASE_SUFFIXES):
        raise ValueError(
            f"the runner wipes store.* in {describe_target(url)}; its name doesn't end in"
            f" {' or '.join(EVAL_DATABASE_SUFFIXES)}. Pass --allow-db to reset it anyway."
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--architecture", choices=get_args(Architecture), required=True)
    parser.add_argument("--only", nargs="+", metavar="ID", help="run only these tests")
    parser.add_argument("--resume", metavar="RUN_ID", help="continue a stopped run")
    parser.add_argument("--min-interval", type=float, default=4.5, help="seconds (default 4.5)")
    parser.add_argument("--rerun-wait", type=float, default=60.0, help="seconds (default 60)")
    parser.add_argument(
        "--allow-db", action="store_true", help="reset a database not named *_dev or *_eval"
    )
    args = parser.parse_args(argv)
    url = database_url()
    try:
        check_eval_database(url, allow=args.allow_db)
    except ValueError as exc:
        parser.error(str(exc))

    tests = load_tests()
    if args.only:
        unknown = set(args.only) - {t.id for t in tests}
        if unknown:
            parser.error(f"no such tests: {', '.join(sorted(unknown))}")
        tests = [t for t in tests if t.id in args.only]
    cfg = load_app_config(eval_mode=True)  # one pinned model, no fallback
    pacer = Pacer(args.min_interval)
    client = ChatClient(cfg, model_factory=paced(get_chat_model, pacer))
    run_id = args.resume or f"{datetime.now(UTC):%Y%m%d-%H%M%S}-{args.architecture}"
    path = RESULTS_DIR / f"{run_id}.json"
    print(f"run {run_id}: {len(tests)} tests on {describe_target(url)}, {cfg.primary.model}")
    with connect(url) as conn:
        conn.autocommit = True
        record = run_suite(
            conn,
            client,
            tests,
            architecture=args.architecture,
            run_id=run_id,
            results_path=path,
            pinned=current_pins(cfg.primary, args.min_interval),
            rerun_wait_s=args.rerun_wait,
            resume=bool(args.resume),
        )
    counts = {s: sum(t["status"] == s for t in record["tests"]) for s in (*GRADED, "not_run")}
    print(f"{counts}; stopped: {record['stopped']}; invalid: {record['invalid']}; {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
