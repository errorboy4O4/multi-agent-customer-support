"""The app uvicorn serves: `uv run uvicorn support.api.main:app` from backend/ (M6)."""

from support.api.app import create_app
from support.api.settings import load_api_settings
from support.llm.client import ChatClient
from support.llm.config import load_app_config

# run_turn writes every model request to log.llm_calls.
app = create_app(load_api_settings(), ChatClient(load_app_config(eval_mode=False)))
