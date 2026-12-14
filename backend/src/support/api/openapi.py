"""Write the API's OpenAPI schema to frontend/openapi.json (M6 plan, decision 11).

From backend/: `uv run python -m support.api.openapi`. The frontend generates its types
from the file, and a backend test fails if the file and the app disagree.

The schema doesn't depend on the settings or the model, so the app is built with
placeholders: no .env, database or model is needed, and none is touched.
"""

import json
import sys
from pathlib import Path
from typing import Any

from langchain_core.language_models import BaseChatModel

from support.api.app import create_app
from support.api.settings import ApiSettings
from support.llm.client import ChatClient
from support.llm.config import AppLLMConfig, LLMConfig

SCHEMA_FILE = Path(__file__).resolve().parents[4] / "frontend" / "openapi.json"
_PLACEHOLDER = LLMConfig(provider="gemini", model="unused", temperature=None, effort="medium")


def _never_used(cfg: LLMConfig) -> BaseChatModel:
    raise RuntimeError("writing the schema never calls a model")


def _no_keys(token: str) -> Any:
    raise AssertionError("the schema never checks a token")


def schema() -> dict[str, Any]:
    settings = ApiSettings(
        database_url="postgresql://unused/unused",
        frontend_origin="http://localhost:5173",
        architecture="router",
        ip_hash_key="unused",
        google_client_id="unused",
        staff_emails=frozenset({"unused@example.com"}),
    )
    cfg = AppLLMConfig(primary=_PLACEHOLDER, fallback=None, fallback_mode="off", eval_mode=False)
    client = ChatClient(cfg, model_factory=_never_used)
    return create_app(settings, client, google_keys=_no_keys).openapi()


def write_schema(path: Path = SCHEMA_FILE) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(schema(), indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    path.write_text(text, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else SCHEMA_FILE
    write_schema(target)
    print(f"wrote {target}")
