"""The API's request and response bodies (M6 plan, Task 2). The frontend's types are
generated from these (decision 11)."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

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


class StaffLogin(_Request):
    # Google's ID token. Real ones are about 1,000-1,500 characters (M8 Task 2).
    credential: str = Field(min_length=1, max_length=4096)


class StaffSession(BaseModel):
    token: str
    email: str


class StaffMe(BaseModel):
    email: str


class ChatRequest(_Request):
    text: Annotated[str, Field(max_length=MAX_MESSAGE_LENGTH)]
    # Made once per message by the page and sent again with every resend (D28). Optional, so
    # a tab opened before a deploy still works.
    message_id: UUID | None = None
    # The reply_id of the last reply on the page when the customer wrote this; a resend keeps it.
    # A yes with a message_id but the wrong reply_id, or none, agrees to nothing (D34).
    in_reply_to: Annotated[int, Field(ge=1, lt=2**63)] | None = None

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
    reply_id: int | None  # sent back as in_reply_to; None if the reply couldn't be saved (D34)


class HistoryMessage(BaseModel):
    role: Literal["customer", "agent"]
    text: str


class ChatMessage(HistoryMessage):
    message_id: UUID | None  # the page's own ID for a customer message (D28)
    reply_id: int | None  # an agent message's ID, sent back as in_reply_to (D34)


class History(BaseModel):
    messages: list[ChatMessage]
    answering: bool  # a turn is running now, so a reply is still coming (D28)
    handoff_id: str | None
    closed: bool


# The staff screens (M6 plan, Task 5; decision 10). Staff sign in with Google (M8; D22).


class RefundItem(BaseModel):
    item_id: str
    product: str
    size: str


class Refund(BaseModel):
    id: int
    order_id: str
    customer_name: str
    items: list[RefundItem]
    amount_inr: str  # exact, from paise: "1299.00"; never a float
    refund_method: Literal["original_payment", "store_credit"]
    reason: str
    status: Literal["pending", "approved", "rejected"]
    paid: bool  # false for an approved request with no payout (M3 decision 3 (i))
    created_at: datetime
    decided_at: datetime | None
    decided_by: str | None  # the staff email; None for the seed's decisions (M8)


class Decision(BaseModel):
    outcome: Literal["approved", "rejected", "already_approved", "already_rejected"]
    request_id: int
    payout_id: int | None


class Handoff(BaseModel):
    id: str  # "HO-<id>", as the customer was told
    reason: str
    summary: str
    customer_name: str
    order_id: str | None
    created_at: datetime
    conversation_id: int | None


class Transcript(BaseModel):
    customer_name: str
    messages: list[HistoryMessage]
