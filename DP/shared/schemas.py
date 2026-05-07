from __future__ import annotations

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
