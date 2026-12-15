"""The app's own INFO lines reach the server's output (M9 plan, Task 3).

uvicorn configures only its own loggers, so without this the `support` loggers' INFO
lines (the cap hits, the proxy diagnostic) are dropped: Python prints only WARNING and
above when a logger has no handler.
"""

import ast
import io
import logging
from collections.abc import Iterator
from pathlib import Path

import pytest

from support.obs.logs import HANDLER_NAME, send_app_logs_to_stderr

MAIN = Path(__file__).resolve().parents[2] / "src" / "support" / "api" / "main.py"


@pytest.fixture
def clean_support_logger() -> Iterator[logging.Logger]:
    logger = logging.getLogger("support")
    level = logger.level
    yield logger
    for handler in [h for h in logger.handlers if h.get_name() == HANDLER_NAME]:
        logger.removeHandler(handler)
    logger.setLevel(level)


def test_info_lines_reach_the_stream_once(clean_support_logger: logging.Logger) -> None:
    first, second = io.StringIO(), io.StringIO()
    send_app_logs_to_stderr(first)
    send_app_logs_to_stderr(second)  # a second call adds nothing
    logging.getLogger("support.api.customer").info("session cap reached: ip")
    assert first.getvalue().count("session cap reached: ip") == 1
    assert second.getvalue() == ""


def test_main_sends_app_logs_to_stderr() -> None:
    # Read without importing: importing main.py loads the API settings from the environment.
    tree = ast.parse(MAIN.read_text(encoding="utf-8"))
    calls = [
        node.func.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    ]
    assert "send_app_logs_to_stderr" in calls
