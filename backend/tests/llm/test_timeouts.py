"""A provider that accepts the connection and never answers (audit, 21 Dec 2026).

Each test points the real provider client at a local socket that never replies, so the
SDK's own timeout is what ends the request. No API key or quota is used.
"""

import socket
import threading
import time
from collections.abc import Iterator
from functools import partial

import pytest
from fakes import ScriptedChatModel
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_groq import ChatGroq
from pydantic import SecretStr

from support.llm import wrapper
from support.llm.client import ChatClient
from support.llm.config import AppLLMConfig, LLMConfig
from support.llm.wrapper import CallRecord, get_chat_model, invoke_with_record

GEMINI = LLMConfig(provider="gemini", model="gemini-test-model", temperature=None, effort="medium")
GROQ = LLMConfig(provider="groq", model="groq-test-model", temperature=0.6, effort="medium")
MESSAGES: list[BaseMessage] = [HumanMessage("Where is my order?")]
SHORT_TIMEOUT_S = 0.5


@pytest.fixture
def silent_server() -> Iterator[str]:
    """A URL whose server accepts connections, reads, and never sends a byte."""
    server = socket.create_server(("127.0.0.1", 0))
    held: list[socket.socket] = []
    stop = threading.Event()

    def accept() -> None:
        server.settimeout(0.1)
        while not stop.is_set():
            try:
                conn, _ = server.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            held.append(conn)  # kept open, never answered

    thread = threading.Thread(target=accept, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.getsockname()[1]}"
    stop.set()
    thread.join(timeout=2)
    for conn in held:
        conn.close()
    server.close()


@pytest.fixture
def hung_providers(monkeypatch: pytest.MonkeyPatch, silent_server: str) -> None:
    """get_chat_model builds the real clients, aimed at the silent server, with a short
    timeout. Everything else about them is what the live app builds."""
    monkeypatch.setattr(wrapper, "REQUEST_TIMEOUT_S", SHORT_TIMEOUT_S)
    monkeypatch.setattr(
        wrapper,
        "ChatGoogleGenerativeAI",
        partial(ChatGoogleGenerativeAI, base_url=silent_server, google_api_key="test-key"),
    )
    monkeypatch.setattr(
        wrapper,
        "ChatGroq",
        partial(ChatGroq, base_url=silent_server, api_key=SecretStr("test-key")),
    )


def test_both_clients_are_built_with_the_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GOOGLE_API_KEY", "test-key")
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    gemini = get_chat_model(GEMINI)
    groq_model = get_chat_model(GROQ)
    assert isinstance(gemini, ChatGoogleGenerativeAI) and isinstance(groq_model, ChatGroq)
    assert gemini.timeout == wrapper.REQUEST_TIMEOUT_S == 30.0
    assert groq_model.request_timeout == wrapper.REQUEST_TIMEOUT_S


@pytest.mark.usefixtures("hung_providers")
@pytest.mark.parametrize("cfg", [GEMINI, GROQ], ids=["gemini", "groq"])
def test_a_provider_that_never_answers_is_a_timeout(cfg: LLMConfig) -> None:
    start = time.monotonic()
    reply, record = invoke_with_record(get_chat_model(cfg), MESSAGES, cfg)
    elapsed = time.monotonic() - start
    assert reply is None
    assert record.error_class == "timeout"
    assert elapsed < 10  # bounded by the timeout, not by the server


@pytest.mark.usefixtures("hung_providers")
def test_a_hung_primary_falls_back_in_the_live_app() -> None:
    fallback = ScriptedChatModel(replies=[AIMessage("Your order is on its way.")])

    def models(cfg: LLMConfig) -> BaseChatModel:
        return get_chat_model(cfg) if cfg.provider == "gemini" else fallback

    seen: list[CallRecord] = []
    config = AppLLMConfig(primary=GEMINI, fallback=GROQ, fallback_mode="always", eval_mode=False)
    chat = ChatClient(config, on_record=seen.append, model_factory=models)
    reply = chat.invoke(MESSAGES, [])
    assert reply.error is None
    assert reply.message is not None and reply.message.text == "Your order is on its way."
    assert [(r.provider, r.error_class) for r in seen] == [("gemini", "timeout"), ("groq", None)]
