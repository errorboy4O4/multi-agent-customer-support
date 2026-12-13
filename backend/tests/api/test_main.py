"""The documented server command (D13: raw IP addresses are never stored or logged)."""

import ast
from pathlib import Path

MAIN = Path(__file__).resolve().parents[2] / "src" / "support" / "api" / "main.py"


def test_documented_command_turns_off_uvicorns_access_log() -> None:
    # Read without importing: importing main.py loads the API settings from the environment.
    doc = ast.get_docstring(ast.parse(MAIN.read_text(encoding="utf-8"))) or ""
    assert "uvicorn support.api.main:app" in doc
    # uvicorn's access log prints each client's address; behind a proxy that is the visitor's.
    assert "--no-access-log" in doc


def test_documented_command_is_the_render_start_command() -> None:
    doc = ast.get_docstring(ast.parse(MAIN.read_text(encoding="utf-8"))) or ""
    # Render routes to the port it names, on every interface (M7 decision 3).
    assert "--host 0.0.0.0" in doc
    assert "--port $PORT" in doc
