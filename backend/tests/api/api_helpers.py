"""Helpers shared by the API tests (M6 plan, Task 2)."""

from fakes import ScriptedChatModel
from fastapi.testclient import TestClient
from google_keys import TEST_CLIENT_ID, FakeGoogleKeys

from support.api.settings import ApiSettings, Caps
from support.llm.client import ChatClient
from support.llm.config import AppLLMConfig, LLMConfig

GEMINI = LLMConfig(provider="gemini", model="gemini-test", temperature=None, effort="medium")
IP_KEY = "test-ip-hash-key"
STAFF_EMAIL = "staff@example.com"
ORIGIN = "http://localhost:5173"


def settings_for(
    url: str,
    caps: Caps | None = None,
    ip_key: str = IP_KEY,
    *,
    reseed: bool = False,
    proxy_hops: int = 0,
    proxy_diagnostic: bool = False,
    trust_cf: bool = False,
    staff: frozenset[str] = frozenset({STAFF_EMAIL}),
) -> ApiSettings:
    return ApiSettings(
        database_url=url,
        frontend_origin=ORIGIN,
        architecture="router",
        ip_hash_key=ip_key,
        caps=caps or Caps(),
        reseed_on_startup=reseed,
        trusted_proxy_hops=proxy_hops,
        proxy_diagnostic=proxy_diagnostic,
        trust_cf_connecting_ip=trust_cf,
        google_client_id=TEST_CLIENT_ID,
        staff_emails=staff,
    )


def chat_client(model: ScriptedChatModel) -> ChatClient:
    cfg = AppLLMConfig(primary=GEMINI, fallback=None, fallback_mode="off", eval_mode=False)
    return ChatClient(cfg, model_factory=lambda _: model)


def start(api: TestClient, customer_id: int = 1) -> dict[str, str]:
    """Start a session; returns the header that carries its token."""
    response = api.post("/api/sessions", json={"customer_id": customer_id})
    assert response.status_code == 200, response.text
    return {"X-Session-Token": response.json()["token"]}


def staff_login(
    api: TestClient, google: FakeGoogleKeys, email: str = STAFF_EMAIL
) -> dict[str, str]:
    """Sign in as staff; returns the header that carries the staff token."""
    response = api.post("/api/staff/login", json={"credential": google.token(email)})
    assert response.status_code == 200, response.text
    return {"X-Staff-Token": response.json()["token"]}
