"""Helpers shared by the API tests (M6 plan, Task 2)."""

from fakes import ScriptedChatModel
from fastapi.testclient import TestClient

from support.api.settings import ApiSettings, Caps
from support.llm.client import ChatClient
from support.llm.config import AppLLMConfig, LLMConfig

GEMINI = LLMConfig(provider="gemini", model="gemini-test", temperature=None, effort="medium")
IP_KEY = "test-ip-hash-key"
ORIGIN = "http://localhost:5173"


def settings_for(
    url: str,
    caps: Caps | None = None,
    ip_key: str = IP_KEY,
    *,
    reseed: bool = False,
    proxy_hops: int = 0,
) -> ApiSettings:
    return ApiSettings(
        database_url=url,
        frontend_origin=ORIGIN,
        architecture="router",
        ip_hash_key=ip_key,
        caps=caps or Caps(),
        reseed_on_startup=reseed,
        trusted_proxy_hops=proxy_hops,
    )


def chat_client(model: ScriptedChatModel) -> ChatClient:
    cfg = AppLLMConfig(primary=GEMINI, fallback=None, fallback_mode="off", eval_mode=False)
    return ChatClient(cfg, model_factory=lambda _: model)


def start(api: TestClient, customer_id: int = 1) -> dict[str, str]:
    """Start a session; returns the header that carries its token."""
    response = api.post("/api/sessions", json={"customer_id": customer_id})
    assert response.status_code == 200, response.text
    return {"X-Session-Token": response.json()["token"]}
