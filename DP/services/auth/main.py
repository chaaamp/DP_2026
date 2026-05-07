from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from shared.database import get_session, init_db
from shared.models import User
from shared.schemas import RegisterRequest, TokenResponse
from shared.security import create_access_token


@asynccontextmanager
async def lifespan(_: FastAPI):
    await init_db()
    yield


app = FastAPI(title="Auth Service", version="1.0.0", lifespan=lifespan)


@app.get("/health")
async def health():
    return {"status": "ok", "service": "auth"}


async def _register_or_login(body: RegisterRequest, session: AsyncSession) -> TokenResponse:
    result = await session.execute(select(User).where(User.telegram_id == body.telegram_id))
    user = result.scalar_one_or_none()
    if user is None:
        user = User(telegram_id=body.telegram_id, username=body.username)
        session.add(user)
        await session.flush()
        await session.refresh(user)
    elif body.username and user.username != body.username:
        user.username = body.username
        await session.flush()
    token = create_access_token(user.id, int(user.telegram_id))
    return TokenResponse(access_token=token, user_id=user.id)


@app.post("/auth/register", response_model=TokenResponse)
async def register(
    body: RegisterRequest,
    session: AsyncSession = Depends(get_session),
):
    return await _register_or_login(body, session)


@app.post("/auth/login", response_model=TokenResponse)
async def login(
    body: RegisterRequest,
    session: AsyncSession = Depends(get_session),
):
    """Для бота то же, что register: выдаёт JWT по telegram_id."""
    return await _register_or_login(body, session)
