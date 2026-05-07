from __future__ import annotations

from datetime import datetime, timedelta, timezone

from jose import JWTError, jwt

from shared.config import settings


def create_access_token(user_id: int, telegram_id: int) -> str:
    expire = datetime.now(timezone.utc) + timedelta(minutes=settings.access_token_expire_minutes)
    payload = {
        "sub": str(user_id),
        "tid": telegram_id,
        "exp": int(expire.timestamp()),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def decode_token(token: str) -> dict:
    return jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])


def verify_user_token(authorization: str | None) -> tuple[int, int]:
    """Возвращает (user_id, telegram_id). Бросает JWTError."""
    if not authorization or not authorization.lower().startswith("bearer "):
        raise JWTError("Missing bearer token")
    token = authorization.split(" ", 1)[1].strip()
    payload = decode_token(token)
    return int(payload["sub"]), int(payload["tid"])
