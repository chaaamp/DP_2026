from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Response
from jose import JWTError
from pydantic import BaseModel
from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from shared.database import get_session, init_db
from shared.models import ChatHistory, UserCard
from shared.schemas import ChatHistoryAppend, UserCardCreate, UserCardOut, UserCardsOut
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


@app.get("/cards", response_model=UserCardsOut)
async def get_cards(
    user_id: int = Depends(get_user_id),
    session: AsyncSession = Depends(get_session),
):
    result = await session.execute(
        select(UserCard).where(UserCard.user_id == user_id).order_by(UserCard.created_at.desc())
    )
    rows = result.scalars().all()
    return UserCardsOut(
        cards=[
            UserCardOut(
                id=r.id,
                bank_name=r.bank_name,
                card_network=r.card_network,
                card_type=r.card_type,
                expires_at=r.expires_at,
            )
            for r in rows
        ]
    )


@app.post("/cards", response_model=UserCardOut, status_code=201)
async def add_card(
    body: UserCardCreate,
    user_id: int = Depends(get_user_id),
    session: AsyncSession = Depends(get_session),
):
    card = UserCard(
        user_id=user_id,
        bank_name=body.bank_name.strip(),
        card_network=body.card_network.strip(),
        card_type=body.card_type.strip() if body.card_type else None,
        expires_at=body.expires_at,
    )
    session.add(card)
    await session.flush()
    return UserCardOut(
        id=card.id,
        bank_name=card.bank_name,
        card_network=card.card_network,
        card_type=card.card_type,
        expires_at=card.expires_at,
    )


@app.delete("/cards/{card_id}")
async def delete_card(
    card_id: int,
    user_id: int = Depends(get_user_id),
    session: AsyncSession = Depends(get_session),
):
    result = await session.execute(
        select(UserCard).where(UserCard.id == card_id, UserCard.user_id == user_id)
    )
    card = result.scalar_one_or_none()
    if card is None:
        raise HTTPException(status_code=404, detail="Card not found")
    await session.delete(card)
    return Response(status_code=204)


@app.get("/cards/expiring-soon", response_model=UserCardsOut)
async def get_expiring_cards(
    only_unnotified: bool = Query(True),
    user_id: int = Depends(get_user_id),
    session: AsyncSession = Depends(get_session),
):
    today = date.today()
    threshold = today + timedelta(days=62)
    filters = [
        UserCard.user_id == user_id,
        UserCard.expires_at.is_not(None),
        UserCard.expires_at >= today,
        UserCard.expires_at <= threshold,
    ]
    if only_unnotified:
        filters.append(
            or_(
                UserCard.expiry_notified_for.is_(None),
                UserCard.expiry_notified_for != UserCard.expires_at,
            )
        )
    result = await session.execute(select(UserCard).where(*filters).order_by(UserCard.expires_at.asc()))
    rows = result.scalars().all()
    return UserCardsOut(
        cards=[
            UserCardOut(
                id=r.id,
                bank_name=r.bank_name,
                card_network=r.card_network,
                card_type=r.card_type,
                expires_at=r.expires_at,
            )
            for r in rows
        ]
    )


@app.post("/cards/{card_id}/mark-expiry-notified", status_code=204)
async def mark_expiry_notified(
    card_id: int,
    user_id: int = Depends(get_user_id),
    session: AsyncSession = Depends(get_session),
):
    result = await session.execute(
        select(UserCard).where(UserCard.id == card_id, UserCard.user_id == user_id)
    )
    card = result.scalar_one_or_none()
    if card is None:
        raise HTTPException(status_code=404, detail="Card not found")
    if card.expires_at is None:
        raise HTTPException(status_code=400, detail="Card has no expiry date")
    card.expiry_notified_for = card.expires_at
    card.expiry_notified_at = datetime.now(timezone.utc)
    return Response(status_code=204)
