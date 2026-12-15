"""The report command (M9 plan, Task 3; D23)."""

import io
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psycopg
import pytest
from log_rows import conversation, llm_call, message, tool_call

from support.obs.cost import load_prices
from support.obs.report import connect_read_only, main, render_report

pytestmark = pytest.mark.db

NOW = datetime(2026, 12, 15, 9, 30, tzinfo=UTC)


def seed(log: psycopg.Connection) -> None:
    c = conversation(log, ip_hash="a" * 64)
    message(log, c, 1, "user", timedelta(minutes=10))
    message(log, c, 2, "assistant", timedelta(minutes=9))
    for _ in range(3):
        llm_call(log, c, provider="gemini", model="gemini-3.5-flash-lite")
    llm_call(log, c, provider="groq", model="openai/gpt-oss-120b")
    llm_call(log, c, provider="gemini", model="some-unlisted-model")
    tool_call(log, c, "get_order_status")


def test_report_is_read_only(fresh_db: str) -> None:
    with (
        connect_read_only(fresh_db) as conn,
        pytest.raises(psycopg.errors.ReadOnlySqlTransaction),
    ):
        conn.execute(
            "INSERT INTO log.conversations (customer_id, architecture) VALUES (1, 'router')"
        )


def test_report_prints_n_beside_every_percentile(log: psycopg.Connection) -> None:
    seed(log)
    report = render_report(log, 7, load_prices(), NOW)
    lines = [line for line in report.splitlines() if "p50" in line]
    assert lines
    assert all("n=" in line for line in lines)
    gemini = next(line for line in lines if "gemini-3.5-flash-lite" in line)
    assert "n=3, weak evidence" in gemini


def test_report_with_no_rows_says_no_data(log: psycopg.Connection) -> None:
    report = render_report(log, 7, load_prices(), NOW)
    assert "no data (n=0)" in report


def test_report_prices_gemini_as_an_upper_bound(log: psycopg.Connection) -> None:
    seed(log)
    report = render_report(log, 7, load_prices(), NOW)
    gemini = next(line for line in report.splitlines() if "| gemini-3.5-flash-lite" in line)
    assert "at most $" in gemini
    assert "https://aistudio.google.com/docs/pricing" in report
    assert "2026-12-15" in report
    assert "₹0" in report


def test_report_prints_tokens_only_for_an_unpriced_model(log: psycopg.Connection) -> None:
    seed(log)
    report = render_report(log, 7, load_prices(), NOW)
    groq = next(line for line in report.splitlines() if "| openai/gpt-oss-120b" in line)
    assert "tokens only" in groq and "$" not in groq
    unlisted = next(line for line in report.splitlines() if "| some-unlisted-model" in line)
    assert "tokens only: no published price matched to logged tokens" in unlisted


def test_report_states_its_window_and_whose_traffic(log: psycopg.Connection) -> None:
    report = render_report(log, 30, load_prices(), NOW)
    assert "last 30 days" in report
    assert "2026-12-15 09:30 UTC" in report
    assert "owner's own checks" in report


def test_report_never_prints_a_hash(log: psycopg.Connection) -> None:
    seed(log)
    assert "a" * 64 not in render_report(log, 7, load_prices(), NOW)
    assert "aaaaaaaa" not in render_report(log, 7, load_prices(), NOW)


def test_main_without_the_variable_names_it_and_exits_2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("REPORT_TEST_URL", raising=False)
    code = main(["--database-url-env", "REPORT_TEST_URL"], env_file=tmp_path / "none.env")
    assert code == 2
    assert "REPORT_TEST_URL is not set" in capsys.readouterr().err


def test_main_prints_the_report(
    fresh_db: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("REPORT_TEST_URL", fresh_db)
    code = main(
        ["--days", "7", "--database-url-env", "REPORT_TEST_URL"], env_file=tmp_path / "none.env"
    )
    out = capsys.readouterr()
    assert code == 0
    assert "last 7 days" in out.out
    assert fresh_db not in out.out + out.err  # the connection string is never printed


def test_main_accepts_only_7_or_30_days(tmp_path: Path) -> None:
    with pytest.raises(SystemExit):
        main(["--days", "10"], env_file=tmp_path / "none.env")


def test_main_prints_the_rupee_sign_on_a_cp1252_console(
    fresh_db: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Windows consoles default to cp1252, which has no ₹: the report crashed there.
    raw = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(raw, encoding="cp1252"))
    monkeypatch.setenv("REPORT_TEST_URL", fresh_db)
    code = main(["--database-url-env", "REPORT_TEST_URL"], env_file=tmp_path / "none.env")
    sys.stdout.flush()
    assert code == 0
    assert "₹0" in raw.getvalue().decode("utf-8")
