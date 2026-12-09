"""The API's request and response bodies (M6 plan, Task 2). The frontend's types are
generated from these (decision 11)."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from support.agents.nodes import Outcome

MAX_MESSAGE_LENGTH = 1000


class _Request(BaseModel):
    # An unexpected field (a customer_id in a chat message, say) is refused, not ignored.
    model_config = ConfigDict(extra="forbid")


class Health(BaseModel):
    status: Literal["ok"]


class Customer(BaseModel):
    id: int
    name: str


class SessionRequest(_Request):
    customer_id: int


class SessionResponse(BaseModel):
    token: str
    customer_name: str


class ChatRequest(_Request):
    text: Annotated[str, Field(max_length=MAX_MESSAGE_LENGTH)]

    @field_validator("text")
    @classmethod
    def _storable(cls, text: str) -> str:
        """Refuse what Postgres can't store, before anything is saved (M4 carry-forward)."""
        if not text.strip():
            raise ValueError("the message is blank")
        try:
            text.encode("utf-8")  # a lone surrogate can't be encoded
        except UnicodeEncodeError:
            raise ValueError("the message contains a character that can't be stored") from None
        if "\x00" in text:  # Postgres text can't hold NUL
            raise ValueError("the message contains a character that can't be stored")
        return text


class ChatResponse(BaseModel):
    reply: str
    outcome: Outcome
    handoff_id: str | None  # "HO-<id>" once the conversation has been handed off
    closed: bool  # true after a handoff: the agent no longer answers (M4 decision 9)


class HistoryMessage(BaseModel):
    role: Literal["customer", "agent"]
    text: str


class History(BaseModel):
    messages: list[HistoryMessage]
    handoff_id: str | None
    closed: bool
