from __future__ import annotations

from datetime import date

from pydantic import BaseModel, Field


class RegisterRequest(BaseModel):
    telegram_id: int = Field(..., ge=1)
    username: str | None = None


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user_id: int


class ChatHistoryAppend(BaseModel):
    user_message: str
    assistant_message: str


class AssistantChatRequest(BaseModel):
    message: str


class AssistantChatResponse(BaseModel):
    reply_markdown: str
    intent: str | None = None
    confidence: float | None = None
    # plain — обычный текст; html — разметка Telegram HTML (<b>, <code>, …)
    reply_format: str = "plain"


class UserCardCreate(BaseModel):
    bank_name: str = Field(..., min_length=2, max_length=255)
    card_network: str = Field(..., min_length=2, max_length=64)
    card_type: str | None = Field(default=None, max_length=64)
    expires_at: date | None = None


class UserCardOut(BaseModel):
    id: int
    bank_name: str
    card_network: str
    card_type: str | None = None
    expires_at: date | None = None


class UserCardsOut(BaseModel):
    cards: list[UserCardOut]
