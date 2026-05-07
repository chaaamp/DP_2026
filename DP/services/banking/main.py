from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException, Response
from jose import JWTError
from pydantic import BaseModel
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from shared.database import get_session, init_db
from shared.models import ChatHistory
from shared.schemas import ChatHistoryAppend
from shared.security import verify_user_token


@asynccontextmanager
async def lifespan(_: FastAPI):
    await init_db()
    yield


app = FastAPI(title="Banking Service", version="1.0.0", lifespan=lifespan)


def get_user_id(authorization: str | None = Header(None)) -> int:
    try:
        user_id, _ = verify_user_token(authorization)
        return user_id
    except JWTError as e:
        raise HTTPException(status_code=401, detail="Invalid or missing token") from e


@app.get("/health")
async def health():
    return {"status": "ok", "service": "banking"}


class ChatMessageOut(BaseModel):
    id: int
    role: str
    content: str


class ChatHistoryOut(BaseModel):
    messages: list[ChatMessageOut]


@app.get("/chat/history", response_model=ChatHistoryOut)
async def get_history(
    user_id: int = Depends(get_user_id),
    session: AsyncSession = Depends(get_session),
):
    result = await session.execute(
        select(ChatHistory)
        .where(ChatHistory.user_id == user_id)
        .order_by(ChatHistory.created_at.asc())
    )
    rows = result.scalars().all()
    return ChatHistoryOut(
        messages=[ChatMessageOut(id=r.id, role=r.role, content=r.content) for r in rows]
    )


@app.post("/chat/history", status_code=201)
async def append_history(
    body: ChatHistoryAppend,
    user_id: int = Depends(get_user_id),
    session: AsyncSession = Depends(get_session),
):
    session.add(
        ChatHistory(user_id=user_id, role="user", content=body.user_message),
    )
    session.add(
        ChatHistory(user_id=user_id, role="assistant", content=body.assistant_message),
    )
    return {"saved": True}


@app.delete("/chat/history")
async def clear_history(
    user_id: int = Depends(get_user_id),
    session: AsyncSession = Depends(get_session),
):
    await session.execute(delete(ChatHistory).where(ChatHistory.user_id == user_id))
    return Response(status_code=204)
