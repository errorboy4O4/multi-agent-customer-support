"""The app uvicorn serves (M6; M7 decision 3).

Locally, from backend/: `uv run uvicorn support.api.main:app --no-access-log`.
On Render (render.yaml): `uv run --no-sync uvicorn support.api.main:app --host 0.0.0.0
--port $PORT --no-access-log`, with DEMO_RESEED=1 and TRUSTED_PROXY_HOPS=1.

`--no-access-log` is required: uvicorn's access log prints each client's address, and
raw IP addresses are never stored or logged (D13). Behind a proxy that address is the
visitor's, so any deployed start command must keep the flag.
"""

from support.api.app import create_app
from support.api.settings import load_api_settings
from support.llm.client import ChatClient
from support.llm.config import load_app_config

# run_turn writes every model request to log.llm_calls.
app = create_app(load_api_settings(), ChatClient(load_app_config(eval_mode=False)))
